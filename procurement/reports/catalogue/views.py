"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   small/static filter option sources for a company

Anything that can grow without bound (vendors, projects, warehouses, items)
lives instead under ``reports/lookups/`` — see ``base.lookup_views``.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error

from cost_center.models import CostCenter
from inventory_management.manage_material_recieve.models import GoodsReceiptNoteStatus
from procurement.purchase_order.models import PurchaseOrderStatusChoices, RequisitionRaisedForPO
from procurement.vendor_bill.models import BillStatus, BillPaymentStatus, MatchStatus
from system_manager.signatory_layer.models import ERPSignatoryApproval

from ..base.report_context import (
    BILL_DATE_BASIS_FIELDS, GRN_DATE_BASIS_FIELDS, PO_DATE_BASIS_FIELDS, ProcurementReportContext,
)
from ..base.views import REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)

GROUP_BY_OPTIONS = [
    {'id': 'vendor-po-item', 'name': 'Vendor ▸ PO ▸ Item'},
    {'id': 'project-item', 'name': 'Project ▸ Item'},
    {'id': 'po', 'name': 'PO only'},
]

PERIOD_OPTIONS = [
    {'id': 'day', 'name': 'Day'},
    {'id': 'week', 'name': 'Week'},
    {'id': 'month', 'name': 'Month'},
]


def _date_basis_options():
    """Union of every surface's date-basis choices, deduped by id (first label wins)."""
    merged = {}
    for source in (PO_DATE_BASIS_FIELDS, GRN_DATE_BASIS_FIELDS, BILL_DATE_BASIS_FIELDS):
        for key in source:
            merged.setdefault(key, {'id': key, 'name': key.replace('_', ' ').title()})
    return list(merged.values())


class ProcurementReportCatalogueViewSet(viewsets.ViewSet):

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            context = ProcurementReportContext(request)

            def choices(source):
                return [{'id': value, 'name': label} for value, label in source]

            payload = {
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                'po_statuses': choices(PurchaseOrderStatusChoices.choices),
                'raise_statuses': choices(RequisitionRaisedForPO.RAISED_FOR_PO_STATUS),
                'grn_statuses': choices(GoodsReceiptNoteStatus.choices),
                'bill_statuses': choices(BillStatus.choices),
                'bill_payment_statuses': choices(BillPaymentStatus.choices),
                'vendor_options': [], 'project_options': [], 'item_category_options': [],
                'match_statuses': choices(MatchStatus.choices),
                'approval_statuses': choices(ERPSignatoryApproval.APPROVAL_STATUS_CHOICES),
                'date_bases': _date_basis_options(),
                'group_by_options': GROUP_BY_OPTIONS,
                'periods': PERIOD_OPTIONS,
                'cost_centers': [],
            }
            company_id = request.query_params.get('company_id')
            if company_id:
                # Multiselect sources for the payables reports (a company's vendors / projects /
                # item categories — bounded lists, so shipped whole rather than type-ahead).
                company = context.resolve_company({'company_id': company_id})
                payload['vendor_options'] = [
                    {'id': str(v.pk), 'name': v.supplier_name}
                    for v in context.company_vendors(company).order_by('supplier_name')]
                payload['project_options'] = [
                    {'id': str(p.pk), 'name': p.project_name or p.pk}
                    for p in context.company_projects(company).order_by('project_name')]
                from inventory_management.models import ItemCategory
                payload['item_category_options'] = [
                    {'id': str(c.pk), 'name': c.name}
                    for c in ItemCategory.objects.filter(company=company).order_by('name')]
                # Cost centre belongs to exactly one project (CostCenter.cost_center_project) —
                # the list means nothing until a project is chosen; the frontend keeps the
                # select disabled until then. Mirrors requisition_management's identical rule.
                project_id = request.query_params.get('project') or request.query_params.get('project_id')
                if project_id:
                    payload['cost_centers'] = [
                        {'id': str(c['id']), 'name': c['cost_center_name']}
                        for c in CostCenter.objects.filter(
                            cost_center_project_id=project_id, company_id=company_id, is_active=True)
                        .order_by('cost_center_name').values('id', 'cost_center_name')
                    ]
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
