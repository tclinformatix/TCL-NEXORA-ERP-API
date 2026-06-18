import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus

from accounting.payment_management.models import Payment
from accounting.payment_management.serializers.payment_serializers import (
    PaymentListSerializer, PaymentDetailSerializer, build_payable_trace,
)
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.bank_management.utils.request_context import get_acting_employee

logger = logging.getLogger(__name__)


class PaymentViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return PaymentService()

    # ── reads ──────────────────────────────────────────────────────────────
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = Payment.objects.select_related('bank_account', 'supplier', 'currency').order_by('-created_at')
        p = request.query_params
        for field in ('company', 'status', 'payment_type', 'supplier', 'bank_account'):
            if p.get(field):
                qs = qs.filter(**{f'{field}_id' if field in ('supplier', 'bank_account') else field: p[field]})
        if p.get('date_from'):
            qs = qs.filter(payment_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(payment_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(PaymentListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            payment = Payment.objects.prefetch_related('allocations', 'status_history').get(pk=pk)
            return Response(PaymentDetailSerializer(payment, context={'request': request}).data)
        except Payment.DoesNotExist:
            return Response({'error': 'Payment not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['GET'], url_path='fetch-open-payables')
    def fetch_open_payables(self, request):
        """Open (BILLED / PARTIALLY_PAID) payables for a supplier, each with its source-doc trace."""
        supplier = request.query_params.get('supplier')
        company = request.query_params.get('company')
        qs = PurchasePayableRecord.objects.filter(
            status__in=[PayableStatus.BILLED, PayableStatus.PARTIALLY_PAID],
        ).select_related(
            'supplier', 'grn', 'purchase_order', 'requisition__requisition_no',
        ).prefetch_related('vendor_bills')
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        if company:
            qs = qs.filter(company_id=company)
        data = []
        for r in qs.order_by('created_at'):
            remaining = (r.total_amount or 0) - (r.settled_amount or 0)
            if remaining <= 0:
                continue
            row = build_payable_trace(r)
            row['id'] = str(r.pk)
            row['supplier'] = str(r.supplier_id)
            data.append(row)
        return Response({'results': data})

    # ── lifecycle ──────────────────────────────────────────────────────────
    @action(detail=False, methods=['POST'], url_path='create')
    def create_payment(self, request):
        try:
            payment = self._service.create_payment(request.data.copy(), get_acting_employee(request))
            return Response(PaymentDetailSerializer(payment, context={'request': request}).data,
                            status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='submit')
    def submit(self, request, pk=None):
        try:
            payment = Payment.objects.get(pk=pk)
            self._service.submit(payment, employee=get_acting_employee(request), request=request)
            return Response(PaymentDetailSerializer(Payment.objects.get(pk=pk),
                                                    context={'request': request}).data)
        except Payment.DoesNotExist:
            return Response({'error': 'Payment not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='approve')
    def approve(self, request, pk=None):
        return self._transition(request, pk, 'approve')

    @action(detail=True, methods=['POST'], url_path='release')
    def release(self, request, pk=None):
        return self._transition(request, pk, 'release')

    @action(detail=True, methods=['POST'], url_path='post')
    def post_payment(self, request, pk=None):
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
            payment = Payment.objects.get(pk=pk)
            reversal_date = request.data.get('reversal_date') or payment.payment_date
            self._service.reverse(payment, reversal_date, reason=request.data.get('reason', ''),
                                  employee=get_acting_employee(request))
            return Response(PaymentDetailSerializer(Payment.objects.get(pk=pk),
                                                    context={'request': request}).data)
        except Payment.DoesNotExist:
            return Response({'error': 'Payment not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            payment = Payment.objects.get(pk=pk)
            getattr(self._service, method)(payment, employee=get_acting_employee(request), **kwargs)
            return Response(PaymentDetailSerializer(Payment.objects.get(pk=pk),
                                                    context={'request': request}).data)
        except Payment.DoesNotExist:
            return Response({'error': 'Payment not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
