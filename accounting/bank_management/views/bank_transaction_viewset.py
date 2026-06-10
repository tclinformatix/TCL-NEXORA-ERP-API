import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.models import BankTransaction
from accounting.bank_management.serializers.bank_serializers import (
    BankTransactionListSerializer, BankTransactionDetailSerializer,
)
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from accounting.bank_management.utils.request_context import get_acting_employee

logger = logging.getLogger(__name__)


class BankTransactionViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return BankTransactionService()

    # ── reads ─────────────────────────────────────────────────────────────────
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = BankTransaction.objects.select_related('bank_account', 'currency').order_by('-txn_date', '-created_at')
        p = request.query_params
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        if p.get('company'):
            qs = qs.filter(company_id=p['company'])
        if p.get('txn_type'):
            qs = qs.filter(txn_type=p['txn_type'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('date_from'):
            qs = qs.filter(txn_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(txn_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankTransactionListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            txn = BankTransaction.objects.prefetch_related('status_history').get(pk=pk)
            return Response(BankTransactionDetailSerializer(txn).data)
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── lifecycle ─────────────────────────────────────────────────────────────
    @action(detail=False, methods=['POST'], url_path='create-draft')
    def create_draft(self, request):
        try:
            txn = self._service.create_draft(request.data.copy(), get_acting_employee(request))
            return Response(BankTransactionDetailSerializer(txn).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='submit')
    def submit(self, request, pk=None):
        return self._transition(request, pk, 'submit')

    @action(detail=True, methods=['POST'], url_path='post')
    def post_txn(self, request, pk=None):
        return self._transition(request, pk, 'post')

    @action(detail=True, methods=['POST'], url_path='cancel')
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @action(detail=True, methods=['POST'], url_path='reverse')
    def reverse(self, request, pk=None):
        try:
            txn = BankTransaction.objects.get(pk=pk)
            reversal_date = request.data.get('reversal_date') or txn.txn_date
            mirror = self._service.reverse(
                txn, reversal_date, reason=request.data.get('reason', ''),
                employee=get_acting_employee(request))
            return Response({'message': 'Transaction reversed.',
                             'reversal_txn': BankTransactionDetailSerializer(mirror).data})
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['POST'], url_path='create-transfer')
    def create_transfer(self, request):
        try:
            pair = self._service.create_transfer(request.data.copy(), get_acting_employee(request))
            return Response({
                'message': 'Transfer posted.',
                'out_txn': BankTransactionDetailSerializer(pair.out_txn).data,
                'in_txn': BankTransactionDetailSerializer(pair.in_txn).data,
            }, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            txn = BankTransaction.objects.get(pk=pk)
            getattr(self._service, method)(txn, employee=get_acting_employee(request), **kwargs)
            return Response(BankTransactionDetailSerializer(
                BankTransaction.objects.get(pk=pk)).data)
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
