"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   filter option sources for a company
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
from inventory_management.models import Item, ItemCategory
from procurement.purchase_order.models import PurchaseOrderStatusChoices
from project_management.models import Project, ProjectWorks
from requisition_management.models import Requisition, RequisitionLineItem
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier
from system_manager.signatory_layer.models import ERPSignatoryApproval

from ..base.domain import scope_to_company
from ..base.report_context import DATE_BASIS_FIELDS, RequisitionReportContext
from ..base.views import REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)

GROUP_BY_OPTIONS = [
    {'id': 'project-date-requisition', 'name': 'Project ▸ Date ▸ Requisition'},
    {'id': 'project-requisition', 'name': 'Project ▸ Requisition'},
    {'id': 'requisition', 'name': 'Requisition only'},
    {'id': 'project-project-work', 'name': 'Project ▸ Division'},
]

PERIOD_OPTIONS = [
    {'id': 'day', 'name': 'Day'},
    {'id': 'week', 'name': 'Week'},
    {'id': 'month', 'name': 'Month'},
]


class RequisitionReportCatalogueViewSet(viewsets.ViewSet):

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
            context = RequisitionReportContext(request)

            def choices(source):
                return [{'id': value, 'name': label} for value, label in source]

            payload = {
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                'statuses': choices(Requisition.REQUISITION_STATUS),
                'priorities': choices(Requisition.PRIORITY_CHOICES),
                'item_types': choices(RequisitionLineItem.ITEM_TYPE),
                'order_statuses': choices(RequisitionLineItem.ITEM_ORDER_STATUS),
                'receive_statuses': choices(RequisitionLineItem.ITEM_RECEIVE_STATUS),
                'issue_statuses': choices(RequisitionLineItem.ITEM_ISSUE_STATUS),
                'transfer_statuses': choices(RequisitionLineItem.ITEM_TRANSFER_STATUS),
                'approval_statuses': choices(ERPSignatoryApproval.APPROVAL_STATUS_CHOICES),
                'po_statuses': choices(PurchaseOrderStatusChoices.choices),
                'date_bases': [{'id': key, 'name': key.replace('_', ' ').title()}
                              for key in DATE_BASIS_FIELDS],
                'group_by_options': GROUP_BY_OPTIONS,
                'periods': PERIOD_OPTIONS,
                'projects': [],
                'project_works': [],
                'cost_centers': [],
                'stores': [],
                'items': [],
                'item_categories': [],
                'employees': [],
                'vendors': [],
            }
            company_id = request.query_params.get('company_id')
            if company_id:
                payload['projects'] = list(
                    scope_to_company(Project.objects.all(), company_id)
                    .order_by('project_name').values('project_code', 'project_name', 'short_name'))
                payload['projects'] = [
                    {'id': p['project_code'],
                     'name': p['short_name'] or p['project_name']}
                    for p in payload['projects']
                ]
                # Project work and cost center each belong to exactly one project
                # (ProjectWorks.project / CostCenter.cost_center_project are both
                # required on the models that use them, and Requisition.clean()
                # rejects a cost center whose project doesn't match) — so neither
                # list means anything until a project is chosen; the frontend
                # keeps both selects disabled until then.
                project_id = request.query_params.get('project') or request.query_params.get('project_id')
                if project_id:
                    payload['project_works'] = [
                        {'id': w['project_work_id'], 'name': w['project_work_name']}
                        for w in scope_to_company(ProjectWorks.objects.all(), company_id)
                        .filter(project_id=project_id)
                        .order_by('project_work_name').values('project_work_id', 'project_work_name')
                    ]
                    payload['cost_centers'] = [
                        {'id': str(c['id']), 'name': c['cost_center_name']}
                        for c in CostCenter.objects.filter(
                            cost_center_project_id=project_id, company_id=company_id, is_active=True)
                        .order_by('cost_center_name').values('id', 'cost_center_name')
                    ]
                payload['stores'] = [
                    {'id': str(w['id']), 'name': w['name']}
                    for w in context.company_stores(company_id).order_by('name').values('id', 'name')
                ]
                payload['item_categories'] = list(
                    ItemCategory.objects.filter(company__id=company_id, is_active=True)
                    .order_by('name').values('id', 'code', 'name'))
                payload['items'] = [
                    {'id': str(item['id']), 'code': item['sku'],
                     'name': f"{item['name']} ({item['sku']})"}
                    for item in Item.objects.filter(company__id=company_id, is_active=True)
                    .order_by('name').values('id', 'name', 'sku')
                ]
                company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
                if company:
                    payload['employees'] = [
                        {'id': e['employee_id'], 'name': e['employee_full_name']}
                        for e in EmployeeModelSnapshot.objects.filter(
                            company_reference_id=company.reference_id, health='active')
                        .order_by('employee_full_name').values('employee_id', 'employee_full_name')
                    ]
                payload['vendors'] = [
                    {'id': str(v['id']), 'name': v['supplier_name']}
                    for v in Supplier.objects.filter(company__id=company_id)
                    .order_by('supplier_name').values('id', 'supplier_name')
                ]
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
