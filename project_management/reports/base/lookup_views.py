"""
Project report picker lookups — paginated/searchable option sources for the
reports hub's filter dropdowns.

Shipping a full list up front is fine for a handful of rows and a real problem
once a company has hundreds of projects, thousands of items or a chart of
accounts. These endpoints follow the codebase's existing picker standard —
mirrors ``requisition_management/reports/base/lookup_views.py``.

Scalability contract (every action)
------------------------------------
``?search=`` + ``?page=`` (``page_size`` default 20, hard-capped at 100),
response ``{'results': [{'id','label',...}], 'next': <bool>}``.

Base path ``/api/project-management/reports/lookups/``:
  - ``projects?company_id=``                      → projects the user may report on
  - ``project-works?company_id=&project=``         → the operational breakdown
  - ``work-types?company_id=&project=``            → work types
  - ``work-breakdowns?company_id=&work_type=``     → the WBS taxonomy
  - ``cost-centers?company_id=&project=``          → cost centers bound to the project
  - ``accounts?company_id=&account_type=``         → chart of accounts
  - ``contracts?company_id=&project=``             → construction contracts
  - ``item-categories?company_id=``                → item categories
  - ``items?company_id=&item_category=``           → items
  - ``vendors?company_id=``                        → suppliers
  - ``employees?company_id=``                      → active employees (managers)

The two hierarchy pickers (``project-works``, ``work-breakdowns``) add a
``parent`` key to each row so the frontend can render a tree from a flat page.
Indenting the label here instead would be wrong: a page is a slice, so a child
can arrive without its parent and any depth computed server-side would be
relative to the page rather than to the tree.
"""

import logging

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from .domain import scope_to_company
from .views import REPORT_FEATURE

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100


class ProjectReportLookupUtils:
    """Read-only, paginated/searchable option sources for the report filter panel."""

    def __init__(self, request):
        self.request = request

    # ── request helpers ────────────────────────────────────────────────────

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    def _param(self, *names):
        for name in names:
            value = self.request.query_params.get(name)
            if value not in (None, '', 'null', 'undefined'):
                return value
        return None

    def _page(self):
        try:
            page = int(self.request.query_params.get('page') or 1)
        except (TypeError, ValueError):
            page = 1
        return max(1, page)

    def _page_size(self, default=_DEFAULT_PAGE_SIZE):
        try:
            size = int(self.request.query_params.get('page_size') or default)
        except (TypeError, ValueError):
            size = default
        return max(1, min(size, _MAX_PAGE_SIZE))

    def _apply_id(self, qs, field='pk'):
        """Narrow to a single record when ``?id=`` is given — resolves the label
        of an already-selected value without downloading the whole list."""
        value = self._param('id')
        if value:
            return qs.filter(**{field: value})
        return qs

    def _paginate(self, qs, formatter, default_size=_DEFAULT_PAGE_SIZE):
        """Slice one page (+1 row to detect a next page without a COUNT) and format it."""
        page, size = self._page(), self._page_size(default=default_size)
        start = (page - 1) * size
        rows = list(qs[start:start + size + 1])
        has_next = len(rows) > size
        return {'results': [formatter(r) for r in rows[:size]], 'next': has_next}

    def _require_company(self):
        company_id = self._param('company_id', 'company')
        if not company_id:
            raise ValidationError('company_id is required.')
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        if not any(str(c.pk) == str(company_id) for c in user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    def _user_locations(self):
        return UserAccessServiceUtils(self.request).get_user_location()[1]

    # ── project and its hierarchies ─────────────────────────────────────────

    def projects(self):
        from project_management.models import Project
        company_id = self._require_company()
        qs = self._apply_id(
            scope_to_company(Project.objects.all(), company_id).filter(
                project_location__in=self._user_locations()),
            'project_code')
        search = self._search()
        if search:
            qs = qs.filter(
                Q(project_name__icontains=search) | Q(project_code__icontains=search)
                | Q(short_name__icontains=search))
        qs = qs.order_by('project_name').values('project_code', 'project_name', 'short_name')
        return self._paginate(qs, lambda p: {
            'id': p['project_code'],
            'label': (f"{p['project_name']} ({p['short_name']})"
                      if p['short_name'] else p['project_name']),
        })

    def project_works(self):
        from project_management.models import ProjectWorks
        company_id = self._require_company()
        qs = self._apply_id(
            scope_to_company(ProjectWorks.objects.all(), company_id), 'project_work_id')
        project = self._param('project', 'project_code', 'project_id')
        if project:
            qs = qs.filter(project_id=project)
        search = self._search()
        if search:
            qs = qs.filter(Q(project_work_name__icontains=search)
                           | Q(project_work_id__icontains=search))
        qs = qs.order_by('project_work_name').values(
            'project_work_id', 'project_work_name', 'parent_work_id')
        return self._paginate(qs, lambda w: {
            'id': w['project_work_id'],
            'label': f"{w['project_work_name']} ({w['project_work_id']})",
            'parent': w['parent_work_id'],
        })

    def work_types(self):
        from project_management.models import WorkType
        company_id = self._require_company()
        qs = self._apply_id(scope_to_company(WorkType.objects.all(), company_id))
        project = self._param('project', 'project_code', 'project_id')
        if project:
            qs = qs.filter(project_id=project)
        search = self._search()
        if search:
            qs = qs.filter(work_type__icontains=search)
        qs = qs.order_by('work_type').values('id', 'work_type', 'project_id')
        return self._paginate(qs, lambda w: {
            'id': str(w['id']), 'label': w['work_type'], 'project': w['project_id'],
        })

    def work_breakdowns(self):
        from project_management.models import WorkBreakdown
        company_id = self._require_company()
        qs = self._apply_id(scope_to_company(WorkBreakdown.objects.all(), company_id))
        work_type = self._param('work_type', 'work_type_id')
        if work_type:
            qs = qs.filter(work_type_id=work_type)
        project = self._param('project', 'project_code', 'project_id')
        if project:
            qs = qs.filter(work_type__project_id=project)
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('code', 'name').values('id', 'name', 'code', 'parent_id')
        return self._paginate(qs, lambda wb: {
            'id': str(wb['id']),
            'label': f"{wb['code']} — {wb['name']}" if wb['code'] else wb['name'],
            'parent': str(wb['parent_id']) if wb['parent_id'] else None,
        })

    # ── finance dimensions ──────────────────────────────────────────────────

    def cost_centers(self):
        from cost_center.models import CostCenter
        company_id = self._require_company()
        # Through the scope map, not company__id: CostCenter.company is nullable,
        # and a cost center bound only to its project would otherwise be missing
        # from this picker while its spend still appears in the report.
        qs = self._apply_id(
            scope_to_company(CostCenter.objects.filter(is_active=True), company_id))
        project = self._param('project', 'project_code', 'project_id')
        if project:
            qs = qs.filter(cost_center_project_id=project)
        search = self._search()
        if search:
            qs = qs.filter(Q(cost_center_name__icontains=search)
                           | Q(short_name__icontains=search))
        qs = qs.order_by('cost_center_name').values(
            'id', 'cost_center_name', 'center_kind', 'cost_center_project_id')
        return self._paginate(qs, lambda c: {
            'id': str(c['id']),
            'label': c['cost_center_name'],
            'kind': c['center_kind'],
            'project': c['cost_center_project_id'],
        })

    def accounts(self):
        from accounting.models import Account
        company_id = self._require_company()
        qs = self._apply_id(Account.objects.filter(company__id=company_id))
        account_type = self._param('account_type')
        if account_type:
            qs = qs.filter(account_type=account_type)
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('code').values('id', 'code', 'name', 'account_type')
        return self._paginate(qs, lambda a: {
            'id': str(a['id']), 'label': f"{a['code']} — {a['name']}",
            'account_type': a['account_type'],
        })

    def contracts(self):
        from project_management.planning_and_forecasting.models import Contract
        company_id = self._require_company()
        qs = self._apply_id(Contract.objects.filter(company__id=company_id))
        project = self._param('project', 'project_code', 'project_id')
        if project:
            qs = qs.filter(project_id=project)
        search = self._search()
        if search:
            qs = qs.filter(Q(contract_no__icontains=search) | Q(title__icontains=search)
                           | Q(client_name__icontains=search))
        qs = qs.order_by('contract_no').values('id', 'contract_no', 'title', 'project_id')
        return self._paginate(qs, lambda c: {
            'id': str(c['id']), 'label': f"{c['contract_no']} — {c['title']}",
            'project': c['project_id'],
        })

    # ── items, vendors, people ──────────────────────────────────────────────

    def item_categories(self):
        from inventory_management.models import ItemCategory
        company_id = self._require_company()
        qs = self._apply_id(
            ItemCategory.objects.filter(company__id=company_id, is_active=True))
        search = self._search()
        if search:
            qs = qs.filter(name__icontains=search)
        qs = qs.order_by('name').values('id', 'name')
        return self._paginate(qs, lambda c: {'id': str(c['id']), 'label': c['name']})

    def items(self):
        from inventory_management.models import Item
        company_id = self._require_company()
        qs = self._apply_id(Item.objects.filter(company__id=company_id, is_active=True))
        category = self._param('item_category', 'category')
        if category:
            qs = qs.filter(sub_category__category_id=category)
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        qs = qs.order_by('name').values('id', 'name', 'sku')
        return self._paginate(qs, lambda i: {
            'id': str(i['id']), 'label': f"{i['name']} ({i['sku']})",
        })

    def vendors(self):
        from supplier_management.models import Supplier
        company_id = self._require_company()
        qs = self._apply_id(Supplier.objects.filter(company__id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(supplier_name__icontains=search) | Q(vendor_code__icontains=search))
        qs = qs.order_by('supplier_name').values('id', 'supplier_name', 'vendor_code')
        return self._paginate(qs, lambda v: {
            'id': str(v['id']),
            'label': (f"{v['supplier_name']} ({v['vendor_code']})"
                      if v['vendor_code'] else v['supplier_name']),
        })

    def employees(self):
        from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
        company_id = self._require_company()
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError('Company not found.')
        qs = self._apply_id(
            EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id, health='active'),
            'employee_id')
        search = self._search()
        if search:
            qs = qs.filter(Q(employee_full_name__icontains=search)
                           | Q(employee_id__icontains=search))
        qs = qs.order_by('employee_full_name').values('employee_id', 'employee_full_name')
        return self._paginate(qs, lambda e: {
            'id': e['employee_id'], 'label': f"{e['employee_full_name']}-{e['employee_id']}",
        }, default_size=8)


class ProjectReportLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the project reports hub's filter panel.

    Gated on ``project-reports.view`` only — a filter option list is not itself
    financial data, and gating it on the financial grant too would leave a user
    with only that grant unable to populate their own filter panel."""

    @property
    def utils(self):
        return ProjectReportLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def projects(self, request):
        return self._respond(lambda: self.utils.projects(), 'projects')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='project-works', permission_classes=[IsAuthenticated])
    def project_works(self, request):
        return self._respond(lambda: self.utils.project_works(), 'project works')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='work-types', permission_classes=[IsAuthenticated])
    def work_types(self, request):
        return self._respond(lambda: self.utils.work_types(), 'work types')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='work-breakdowns', permission_classes=[IsAuthenticated])
    def work_breakdowns(self, request):
        return self._respond(lambda: self.utils.work_breakdowns(), 'work breakdowns')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.cost_centers(), 'cost centers')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='accounts', permission_classes=[IsAuthenticated])
    def accounts(self, request):
        return self._respond(lambda: self.utils.accounts(), 'accounts')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='contracts', permission_classes=[IsAuthenticated])
    def contracts(self, request):
        return self._respond(lambda: self.utils.contracts(), 'contracts')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='item-categories', permission_classes=[IsAuthenticated])
    def item_categories(self, request):
        return self._respond(lambda: self.utils.item_categories(), 'item categories')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='items', permission_classes=[IsAuthenticated])
    def items(self, request):
        return self._respond(lambda: self.utils.items(), 'items')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='vendors', permission_classes=[IsAuthenticated])
    def vendors(self, request):
        return self._respond(lambda: self.utils.vendors(), 'vendors')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='employees', permission_classes=[IsAuthenticated])
    def employees(self, request):
        return self._respond(lambda: self.utils.employees(), 'employees')
