import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.payment_management.models import Payment
from accounting.payment_management.serializers.payment_serializers import (
    PaymentListSerializer, PaymentDetailSerializer, build_bill_trace,
)
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.bank_management.utils.request_context import get_acting_employee

from audit.mixins import AuditLogMixin
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

logger = logging.getLogger(__name__)

# _transition method → (audit action, human operation) for the CRUD audit trail.
_AUDIT_TRANSITIONS = {
    'approve': ('APPROVE', 'Approved payment'),
    'release': ('UPDATE', 'Released payment'),
    'post': ('UPDATE', 'Posted payment to GL'),
    'reject': ('REJECT', 'Rejected payment'),
    'cancel': ('UPDATE', 'Cancelled payment'),
}


class PaymentViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return PaymentService()

    @property
    def _audit(self):
        if not hasattr(self, '_audit_logger'):
            self._audit_logger = AuditLogMixin()
        return self._audit_logger

    @property
    def _user_companies(self):
        """Companies this user may act in (all of them, for a superuser)."""
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return user_companies

    def _get_payment(self, pk):
        """Fetch a payment scoped to the caller's companies.

        A permission grant is company-scoped, so the lookup has to be too — otherwise
        anyone holding payment-management.approve could approve another company's
        payment simply by knowing its id.

        Deliberately NOT using SystemManager.validate_user_access(): that helper raises
        on a cross-company hit and then swallows its own exception, falling back to an
        unscoped `filter(pk=pk)` — so it hands back the very record it just refused.
        Money movement can't be built on that.
        """
        payment = Payment.objects.filter(pk=pk, company__in=self._user_companies).first()
        if not payment:
            raise ValidationError('Payment not found, or not accessible for your company.')
        return payment

    # ── reads ──────────────────────────────────────────────────────────────
    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        # Scope first, then let the client narrow within what they may already see.
        qs = Payment.objects.select_related(
            'bank_account', 'supplier', 'currency'
        ).filter(company__in=self._user_companies).order_by('-created_at')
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

    @require_hrm_permission('payment-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_one(self, request, pk=None):
        try:
            payment = self._get_payment(pk)
            return Response(PaymentDetailSerializer(payment, context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-open-payables',
            permission_classes=[IsAuthenticated])
    def fetch_open_payables(self, request):
        """
        What can be paid to a supplier: POSTED vendor bills with an open amount (total payable
        less payments and supplier credits), each with its Requisition → PO → GRN trace.
        """
        from procurement.vendor_bill.models import VendorBill, BillStatus
        supplier = request.query_params.get('supplier')
        company = request.query_params.get('company')
        qs = VendorBill.objects.filter(
            status=BillStatus.POSTED, company__in=self._user_companies,
        ).select_related('supplier', 'purchase_order', 'currency').prefetch_related(
            'payable_records__grn', 'payable_records__requisition__requisition_no',
        )
        if supplier:
            qs = qs.filter(supplier_id=supplier)
        if company:
            qs = qs.filter(company_id=company)
        data = []
        for bill in qs.order_by('supplier_invoice_date', 'created_at'):
            if bill.open_amount <= 0:
                continue
            row = build_bill_trace(bill)
            row['id'] = str(bill.pk)
            row['supplier'] = str(bill.supplier_id)
            data.append(row)
        return Response({'results': data})

    # ── lifecycle ──────────────────────────────────────────────────────────
    @require_hrm_permission('payment-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_payment(self, request):
        try:
            payment = self._service.create_payment(request.data.copy(), get_acting_employee(request))
            self._audit.log_action(request, 'CREATE', payment, operation='Created payment')
            return Response(PaymentDetailSerializer(payment, context={'request': request}).data,
                            status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('payment-management', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            payment = self._get_payment(pk)
            old_status = payment.status
            self._service.submit(payment, employee=get_acting_employee(request), request=request)
            self._audit.log_action(request, 'UPDATE', payment, operation='Submitted payment for approval',
                                   changes={'status': {'old': old_status, 'new': payment.status}})
            return Response(PaymentDetailSerializer(self._get_payment(pk),
                                                    context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('payment-management', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        return self._transition(request, pk, 'approve')

    @require_hrm_permission('payment-management', 'release')
    @action(detail=True, methods=['POST'], url_path='release', permission_classes=[IsAuthenticated])
    def release(self, request, pk=None):
        return self._transition(request, pk, 'release')

    @require_hrm_permission('payment-management', 'post')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_payment(self, request, pk=None):
        return self._transition(request, pk, 'post')

    @require_hrm_permission('payment-management', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        return self._transition(request, pk, 'reject', reason=request.data.get('rejection_reason', ''))

    @require_hrm_permission('payment-management', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @require_hrm_permission('payment-management', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        try:
            payment = self._get_payment(pk)
            old_status = payment.status
            reversal_date = request.data.get('reversal_date') or payment.payment_date
            self._service.reverse(payment, reversal_date, reason=request.data.get('reason', ''),
                                  employee=get_acting_employee(request))
            self._audit.log_action(request, 'UPDATE', payment, operation='Reversed payment',
                                   changes={'status': {'old': old_status, 'new': payment.status}})
            return Response(PaymentDetailSerializer(self._get_payment(pk),
                                                    context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            payment = self._get_payment(pk)
            old_status = payment.status
            getattr(self._service, method)(payment, employee=get_acting_employee(request), **kwargs)
            audit_action, operation = _AUDIT_TRANSITIONS.get(method, ('UPDATE', f'{method.title()} payment'))
            self._audit.log_action(request, audit_action, payment, operation=operation,
                                   changes={'status': {'old': old_status, 'new': payment.status}})
            return Response(PaymentDetailSerializer(self._get_payment(pk),
                                                    context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── audit history ────────────────────────────────────────────────────────
    @require_hrm_permission('payment-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            payment = self._get_payment(pk)
            history = get_object_audit_history(
                obj=payment, identifier_fields=build_identifier_fields(payment), label='Payment')
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('payment-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Payment,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Payment model history failed: {flatten_error(e)}", exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
