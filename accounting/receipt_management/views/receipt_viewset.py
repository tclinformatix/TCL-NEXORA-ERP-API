import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.receipt_management.models import Receipt
from accounting.receipt_management.serializers.receipt_serializers import (
    ReceiptListSerializer, ReceiptDetailSerializer,
)
from accounting.receipt_management.utils.receipt_service import ReceiptService
from accounting.bank_management.utils.request_context import get_acting_employee

logger = logging.getLogger(__name__)


class ReceiptViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return ReceiptService()

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = Receipt.objects.select_related('bank_account', 'currency').order_by('-created_at')
        p = request.query_params
        if p.get('company'):
            qs = qs.filter(company_id=p['company'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('receipt_type'):
            qs = qs.filter(receipt_type=p['receipt_type'])
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        if p.get('date_from'):
            qs = qs.filter(receipt_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(receipt_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ReceiptListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            receipt = Receipt.objects.prefetch_related('allocations', 'status_history').get(pk=pk)
            return Response(ReceiptDetailSerializer(receipt).data)
        except Receipt.DoesNotExist:
            return Response({'error': 'Receipt not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_receipt(self, request):
        try:
            receipt = self._service.create_receipt(request.data.copy(), get_acting_employee(request))
            return Response(ReceiptDetailSerializer(receipt).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='allocate')
    def allocate(self, request, pk=None):
        try:
            receipt = Receipt.objects.get(pk=pk)
            self._service.add_allocation(receipt, request.data.copy(), get_acting_employee(request))
            return Response(ReceiptDetailSerializer(Receipt.objects.get(pk=pk)).data)
        except Receipt.DoesNotExist:
            return Response({'error': 'Receipt not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='submit')
    def submit(self, request, pk=None):
        return self._transition(request, pk, 'submit')

    @action(detail=True, methods=['POST'], url_path='approve')
    def approve(self, request, pk=None):
        return self._transition(request, pk, 'approve')

    @action(detail=True, methods=['POST'], url_path='post')
    def post_receipt(self, request, pk=None):
        return self._transition(request, pk, 'post')

    @action(detail=True, methods=['POST'], url_path='reject')
    def reject(self, request, pk=None):
        return self._transition(request, pk, 'reject', reason=request.data.get('rejection_reason', ''))

    @action(detail=True, methods=['POST'], url_path='cancel')
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @action(detail=True, methods=['POST'], url_path='reverse')
    def reverse(self, request, pk=None):
        try:
            receipt = Receipt.objects.get(pk=pk)
            reversal_date = request.data.get('reversal_date') or receipt.receipt_date
            self._service.reverse(receipt, reversal_date, reason=request.data.get('reason', ''),
                                  employee=get_acting_employee(request))
            return Response(ReceiptDetailSerializer(Receipt.objects.get(pk=pk)).data)
        except Receipt.DoesNotExist:
            return Response({'error': 'Receipt not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            receipt = Receipt.objects.get(pk=pk)
            getattr(self._service, method)(receipt, employee=get_acting_employee(request), **kwargs)
            return Response(ReceiptDetailSerializer(Receipt.objects.get(pk=pk)).data)
        except Receipt.DoesNotExist:
            return Response({'error': 'Receipt not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
