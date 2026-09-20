import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.vendor_bill.utils.vendor_bill_request_utils import VendorBillRequestUtils
from procurement.vendor_bill.serializers.vendor_bill_serializers import (
    VendorBillListSerializer, VendorBillDetailSerializer,
)
from procurement.vendor_bill.models import VendorBill

from audit.mixins import AuditLogMixin
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class VendorBillViewSet(viewsets.ViewSet):
    """
    ViewSet for Vendor Bill / GRNI (three-way match → real Accounts Payable).

    Endpoints (under /procurement/vendor-bill/):
        GET  /fetch/                 – list bills (filterable)
        GET  /billable-grns/         – GRN lines available to bill
        GET  /{id}/detail/           – full bill detail + lines
        POST /create/                – create a DRAFT bill from GRN lines
        PUT  /{id}/update/           – edit a DRAFT bill
        GET  /{id}/match/            – three-way match statistics
        POST /{id}/submit-approval/  – DRAFT → PENDING_APPROVAL (blocks on EXCEPTION)
        POST /{id}/reject/           – reject (pre-posting)
        POST /{id}/reverse/          – POSTED → REVERSED
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return VendorBillRequestUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _audit(self):
        if not hasattr(self, '_audit_logger'):
            self._audit_logger = AuditLogMixin()
        return self._audit_logger

    def _log(self, request, action_name, bill, operation):
        """Record a CRUD audit entry, capturing the resulting status."""
        try:
            bill.refresh_from_db(fields=['status'])
        except Exception:
            pass
        self._audit.log_action(request, action_name, bill, operation=operation,
                               changes={'status': getattr(bill, 'status', None)})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'status': request.query_params.get('status'),
                'match_status': request.query_params.get('match_status'),
                'supplier': request.query_params.get('supplier'),
                'purchase_order': request.query_params.get('purchase_order'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
            }.items() if v is not None}

            queryset = self.utils.fetch_bills(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    VendorBillListSerializer(page, many=True).data)
            return Response({'results': VendorBillListSerializer(queryset, many=True).data})
        except Exception as e:
            logger.error('vendor bill fetch failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='billable-grns',
            permission_classes=[IsAuthenticated])
    def billable_grns(self, request):
        params = {
            'supplier': request.query_params.get('supplier'),
            'purchase_order': request.query_params.get('purchase_order'),
        }
        return Response({'data': self.utils.billable_grns(params)})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='billable-landed-grns',
            permission_classes=[IsAuthenticated])
    def billable_landed_grns(self, request):
        params = {
            'supplier': request.query_params.get('supplier'),
            'purchase_order': request.query_params.get('purchase_order'),
        }
        return Response({'data': self.utils.billable_landed_grns(params)})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': VendorBillDetailSerializer(bill, context={'request': request}).data})

    @require_hrm_permission('vendor-bill', 'create')
    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_bill(self, request):
        bill, error = self.utils.create_bill(request.data)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_400_BAD_REQUEST)
        self._audit.log_action(request, 'CREATE', bill, operation='Created vendor bill')
        return Response(
            {'message': f'Vendor Bill {bill.bill_no} created.',
             'data': VendorBillDetailSerializer(bill).data},
            status=STATUS.HTTP_201_CREATED,
        )

    @require_hrm_permission('vendor-bill', 'update')
    @action(detail=True, methods=['PUT'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_bill(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        updated, err = self.utils.update_bill(bill, request.data)
        if err:
            return Response({'error': err}, status=STATUS.HTTP_400_BAD_REQUEST)
        self._audit.log_action(request, 'UPDATE', updated, operation='Updated vendor bill')
        return Response({'message': f'Vendor Bill {updated.bill_no} updated.',
                         'data': VendorBillDetailSerializer(updated).data})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=True, methods=['GET'], url_path='match',
            permission_classes=[IsAuthenticated])
    def match(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.match(bill)

    @require_hrm_permission('vendor-bill', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval',
            permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        resp = self.utils.submit_for_approval(bill)
        if resp.status_code < 400:
            self._log(request, 'UPDATE', bill, 'Submitted vendor bill for approval')
        return resp

    @require_hrm_permission('vendor-bill', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject',
            permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        resp = self.utils.reject(bill, request.data)
        if resp.status_code < 400:
            self._log(request, 'REJECT', bill, 'Rejected vendor bill')
        return resp

    @require_hrm_permission('vendor-bill', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse',
            permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        resp = self.utils.reverse(bill, request.data)
        if resp.status_code < 400:
            self._log(request, 'UPDATE', bill, 'Reversed vendor bill')
        return resp

    @require_hrm_permission('vendor-bill', 'hold')
    @action(detail=True, methods=['POST'], url_path='payment-hold',
            permission_classes=[IsAuthenticated])
    def payment_hold(self, request, pk=None):
        """Put a disputed bill on payment hold (skipped by oldest-first allocation) or release it.
        Body: {"hold": true|false, "reason": "..."} — a reason is required to hold."""
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            from accounting.bank_management.utils.request_context import get_acting_employee
            from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
            hold = str(request.data.get('hold')).lower() in ('1', 'true')
            VendorBillService.set_payment_hold(bill, hold, request.data.get('reason', ''),
                                               get_acting_employee(request))
            self._log(request, 'UPDATE', bill, 'Put vendor bill on payment hold' if hold else 'Released payment hold')
            bill.refresh_from_db()
            return Response({'id': str(bill.pk), 'payment_hold': bill.payment_hold, 'hold_reason': bill.hold_reason})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── audit history ────────────────────────────────────────────────────────
    @require_hrm_permission('vendor-bill', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history',
            permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            history = get_object_audit_history(
                obj=bill, identifier_fields=build_identifier_fields(bill), label='Vendor Bill')
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-bill', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history',
            permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=VendorBill,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('vendor bill model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
