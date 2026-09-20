"""
Vendor credits and Vendor Adjustments — API.

  /procurement/vendor-advance/
    GET  fetch/                      credits (advances + AP credits), filterable
    GET  {id}/detail/                one credit with where it was used / refunded
    GET  usable-for-bill/?bill=      credits that fit a bill, with what each can still give

  /procurement/vendor-adjustment/
    GET  fetch/  GET {id}/detail/  GET suggest/?bill=
    POST create/  POST {id}/update/  POST {id}/submit|approve|reject|cancel|post|reverse/
    GET  {id}/get-history/

Every lookup is scoped to the caller's companies (same rule as payments: a permission grant is
company-scoped, so reading or acting on another company's document by id must be impossible).
"""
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
from accounting.bank_management.utils.request_context import get_acting_employee
from audit.mixins import AuditLogMixin
from audit.utils import get_object_audit_history, build_identifier_fields

from procurement.vendor_advance.models import VendorAdvance, VendorAdjustment
from procurement.vendor_advance.serializers.vendor_advance_serializers import (
    VendorAdvanceSerializer, VendorAdjustmentListSerializer, VendorAdjustmentDetailSerializer,
)
from procurement.vendor_advance.utils.vendor_advance_service import (
    VendorAdvanceService, credit_fits_bill, bill_projects,
)
from procurement.vendor_advance.utils.vendor_adjustment_service import VendorAdjustmentService

logger = logging.getLogger(__name__)


class _CompanyScoped:
    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _user_companies(self):
        _, companies = UserAccessServiceUtils(self.request).get_user_company()
        return companies

    def _bill(self, pk):
        from procurement.vendor_bill.models import VendorBill
        bill = VendorBill.objects.filter(pk=pk, company__in=self._user_companies).first()
        if bill is None:
            raise ValidationError('Vendor bill not found, or not accessible for your company.')
        return bill


class VendorAdvanceViewSet(_CompanyScoped, viewsets.ViewSet):

    @require_hrm_permission('vendor-advance', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        qs = VendorAdvance.objects.select_related(
            'supplier', 'purchase_order', 'project', 'currency', 'source_payment', 'source_bill',
        ).filter(company__in=self._user_companies).order_by('-advance_date', '-created_at')
        p = request.query_params
        for key, field in (('company', 'company_id'), ('supplier', 'supplier_id'), ('status', 'status'),
                           ('kind', 'kind'), ('purchase_order', 'purchase_order_id'), ('project', 'project_id')):
            if p.get(key):
                qs = qs.filter(**{field: p[key]})
        if p.get('open_only') in ('1', 'true', 'True'):
            qs = qs.filter(status__in=('OPEN', 'PARTIAL'))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(VendorAdvanceSerializer(page, many=True).data)

    @require_hrm_permission('vendor-advance', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        credit = VendorAdvance.objects.filter(pk=pk, company__in=self._user_companies).first()
        if credit is None:
            return Response({'error': 'Vendor credit not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        data = VendorAdvanceSerializer(credit).data
        data['available'] = str(VendorAdvanceService().available(credit))
        data['adjustments'] = [
            {'adjustment_id': str(l.adjustment_id), 'adjustment_no': l.adjustment.adjustment_no,
             'status': l.adjustment.status, 'date': l.adjustment.adjustment_date, 'bill_no': l.vendor_bill.bill_no,
             'amount': str(l.amount), 'ait_released': str(l.ait_released)}
            for l in credit.adjustment_lines.select_related('adjustment', 'vendor_bill').order_by('adjustment__adjustment_date')
        ]
        return Response(data)

    @require_hrm_permission('vendor-advance', 'view')
    @action(detail=False, methods=['GET'], url_path='usable-for-bill', permission_classes=[IsAuthenticated])
    def usable_for_bill(self, request):
        """Credits of the bill's supplier that may settle it, with what each can still give."""
        try:
            bill = self._bill(request.query_params.get('bill'))
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        service = VendorAdvanceService()
        projects = bill_projects(bill)
        rows = []
        for credit in service.open_credits(bill.company, bill.supplier):
            data = VendorAdvanceSerializer(credit).data
            data['available'] = str(service.available(credit))
            data['blocked_reason'] = credit_fits_bill(credit, bill, projects)
            rows.append(data)
        return Response({'results': rows})


class VendorAdjustmentViewSet(_CompanyScoped, viewsets.ViewSet):

    @property
    def _service(self):
        return VendorAdjustmentService()

    @property
    def _audit(self):
        if not hasattr(self, '_audit_logger'):
            self._audit_logger = AuditLogMixin()
        return self._audit_logger

    def _get(self, pk):
        adjustment = VendorAdjustment.objects.filter(pk=pk, company__in=self._user_companies).first()
        if adjustment is None:
            raise ValidationError('Vendor adjustment not found, or not accessible for your company.')
        return adjustment

    def _detail(self, adjustment):
        adjustment = VendorAdjustment.objects.get(pk=adjustment.pk)
        return Response(VendorAdjustmentDetailSerializer(adjustment, context={'request': self.request}).data)

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        qs = VendorAdjustment.objects.select_related('supplier').filter(
            company__in=self._user_companies).order_by('-created_at')
        p = request.query_params
        for key, field in (('company', 'company_id'), ('supplier', 'supplier_id'), ('status', 'status')):
            if p.get(key):
                qs = qs.filter(**{field: p[key]})
        if p.get('bill'):
            qs = qs.filter(lines__vendor_bill_id=p['bill']).distinct()
        if p.get('date_from'):
            qs = qs.filter(adjustment_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(adjustment_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(VendorAdjustmentListSerializer(page, many=True).data)

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self._get(pk))
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── pickers (gated by vendor-adjustment, so an adjustments user never 403s elsewhere) ──
    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups/companies', permission_classes=[IsAuthenticated])
    def lookup_companies(self, request):
        rows = [{'id': str(c.pk), 'label': c.company_name} for c in self._user_companies]
        return Response({'results': sorted(rows, key=lambda r: r['label'] or '')})

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups/suppliers', permission_classes=[IsAuthenticated])
    def lookup_suppliers(self, request):
        """Suppliers of the company that hold an open advance or credit."""
        company_id = request.query_params.get('company_id')
        if not any(str(c.pk) == str(company_id) for c in self._user_companies):
            return Response({'error': 'Company not found, or not accessible for your account.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        qs = VendorAdvance.objects.filter(company_id=company_id, status__in=('OPEN', 'PARTIAL')).values(
            'supplier_id', 'supplier__supplier_name').distinct()
        search = (request.query_params.get('search') or '').strip().lower()
        rows = [{'id': str(r['supplier_id']), 'label': r['supplier__supplier_name']} for r in qs
                if not search or search in (r['supplier__supplier_name'] or '').lower()]
        return Response({'results': sorted(rows, key=lambda r: r['label'] or '')})

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups/open-bills', permission_classes=[IsAuthenticated])
    def lookup_open_bills(self, request):
        """The supplier's posted bills with something left to settle, oldest first."""
        from procurement.vendor_bill.models import VendorBill, BillStatus
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        from accounting.payment_management.serializers.payment_serializers import build_bill_trace
        p = request.query_params
        bills = [b for b in VendorBill.objects.filter(
            company__in=self._user_companies, supplier_id=p.get('supplier'), status=BillStatus.POSTED,
        ).select_related('supplier', 'purchase_order', 'currency').order_by('supplier_invoice_date', 'created_at', 'bill_no')
            if b.open_amount > 0]
        reservations = APSettlementService.reservations([b.pk for b in bills],
                                                        exclude_adjustment_id=p.get('exclude_adjustment'))
        return Response({'results': [dict(build_bill_trace(b, reservations.get(str(b.pk))), id=str(b.pk))
                                     for b in bills]})

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups/open-credits', permission_classes=[IsAuthenticated])
    def lookup_open_credits(self, request):
        """The supplier's usable advances / credits with what each can still give."""
        p = request.query_params
        service = VendorAdvanceService()
        rows = []
        for credit in VendorAdvance.objects.filter(
            company__in=self._user_companies, supplier_id=p.get('supplier'), status__in=('OPEN', 'PARTIAL'),
        ).select_related('purchase_order', 'project', 'currency').order_by('advance_date', 'created_at'):
            data = VendorAdvanceSerializer(credit).data
            data['available'] = str(service.available(credit, exclude_adjustment_id=p.get('exclude_adjustment')))
            rows.append(data)
        return Response({'results': rows})

    @require_hrm_permission('vendor-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='suggest', permission_classes=[IsAuthenticated])
    def suggest(self, request):
        """Proposed lines for a bill (read-only; nothing is created)."""
        try:
            bill = self._bill(request.query_params.get('bill'))
            return Response({'results': self._service.suggest_lines(bill)})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('vendor-adjustment', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_adjustment(self, request):
        try:
            from supplier_management.models import Vendor
            supplier = Vendor.objects.filter(pk=request.data.get('supplier'),
                                             company__in=self._user_companies).first()
            if supplier is None:
                raise ValidationError('Supplier not found, or not accessible for your company.')
            adjustment = self._service.create(request.data.copy(), get_acting_employee(request))
            self._audit.log_action(request, 'CREATE', adjustment, operation='Created vendor adjustment')
            response = self._detail(adjustment)
            response.status_code = STATUS.HTTP_201_CREATED
            return response
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('vendor-adjustment', 'create')
    @action(detail=True, methods=['POST'], url_path='update', permission_classes=[IsAuthenticated])
    def update_adjustment(self, request, pk=None):
        try:
            adjustment = self._service.update(self._get(pk), request.data.copy(), get_acting_employee(request))
            self._audit.log_action(request, 'UPDATE', adjustment, operation='Edited vendor adjustment')
            return self._detail(adjustment)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, http_request, pk, method, audit_action, operation, **kwargs):
        """
        Run one lifecycle step and return the fresh detail.

        The parameter is ``http_request``, not ``request``: ``submit`` forwards
        ``request=`` on to the service (the signatory chain needs it), which would
        otherwise collide with this frame's own argument.
        """
        try:
            adjustment = self._get(pk)
            old = adjustment.status
            adjustment = getattr(self._service, method)(
                adjustment, employee=get_acting_employee(http_request), **kwargs)
            self._audit.log_action(http_request, audit_action, adjustment, operation=operation,
                                   changes={'status': {'old': old, 'new': adjustment.status}})
            return self._detail(adjustment)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('vendor-adjustment', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        return self._transition(request, pk, 'submit', 'UPDATE', 'Submitted vendor adjustment', request=request)

    @require_hrm_permission('vendor-adjustment', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        return self._transition(request, pk, 'approve', 'APPROVE', 'Approved vendor adjustment')

    @require_hrm_permission('vendor-adjustment', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        return self._transition(request, pk, 'reject', 'REJECT', 'Rejected vendor adjustment',
                                reason=request.data.get('rejection_reason', ''))

    @require_hrm_permission('vendor-adjustment', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', 'UPDATE', 'Cancelled vendor adjustment',
                                reason=request.data.get('reason', ''))

    @require_hrm_permission('vendor-adjustment', 'post')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_adjustment(self, request, pk=None):
        return self._transition(request, pk, 'post', 'UPDATE', 'Posted vendor adjustment to GL')

    @require_hrm_permission('vendor-adjustment', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(request, pk, 'reverse', 'UPDATE', 'Reversed vendor adjustment',
                                reversal_date=request.data.get('reversal_date') or None,
                                reason=request.data.get('reason', ''))

    @require_hrm_permission('vendor-adjustment', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            adjustment = self._get(pk)
            return Response(get_object_audit_history(
                obj=adjustment, identifier_fields=build_identifier_fields(adjustment), label='Vendor Adjustment'))
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
