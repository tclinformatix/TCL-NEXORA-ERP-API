"""
Accounting report picker lookups — paginated/searchable option sources for the reports hub's
filter dropdowns.

Why these exist
----------------
A chart of accounts runs to thousands of rows, and so can the party register. The catalogue's
``catalogue/utils/`` endpoint hands back only small, bounded lists (account types, depth choices,
fiscal years, voucher types). Anything that can grow without bound gets its own paginated,
searchable picker here instead. Mirrors ``procurement.reports.base.lookup_views`` exactly.

Scalability contract (every action)
------------------------------------
``?search=`` + ``?page=`` (``page_size`` default 20, hard-capped at 100), response
``{'results': [{'id','label',...}], 'next': <bool>}``.

Base path ``/api/accounting/reports/lookups/``:
  - ``accounts?company_id=&coa_entity=``              → accounts in one chart, code — name
  - ``postable-accounts?company_id=&coa_entity=``      → the same, excluding header accounts
  - ``cost-centers?company_id=&project=``              → cost centres, optionally within a project
  - ``projects?company_id=``                           → projects in that company
  - ``parties?company_id=&entity_type=``               → subsidiary entities (supplier/customer/…)
  - ``journals?company_id=``                           → voucher types
  - ``bank-accounts?company_id=``                      → bank accounts, "Bank — A/C no"
  - ``fiscal-periods?company_id=&fiscal_year=``        → periods, newest year first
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

from .domain import coa_scope_q, scope_to_company
from .views import REPORT_FEATURE

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100


class AccountingReportLookupUtils:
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

    def _apply_id(self, queryset, field='pk'):
        """Narrow to a single record when ``?id=`` is given — resolves the label of an
        already-selected value without downloading the whole list."""
        value = self._param('id')
        if value:
            return queryset.filter(**{field: value})
        return queryset

    def _paginate(self, queryset, formatter, default_size=_DEFAULT_PAGE_SIZE):
        """Slice one page (+1 row to detect a next page without a COUNT query) and format it."""
        page, size = self._page(), self._page_size(default=default_size)
        start = (page - 1) * size
        rows = list(queryset[start:start + size + 1])
        has_next = len(rows) > size
        return {'results': [formatter(row) for row in rows[:size]], 'next': has_next}

    def _require_company(self):
        company_id = self._param('company_id', 'company')
        if not company_id:
            raise ValidationError('company_id is required.')
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        if not any(str(company.pk) == str(company_id) for company in user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    def _coa_scope(self):
        """
        The chart-of-accounts filter, decoded from the same opaque token the report reads.

        Mother COA (all fields blank) is the default and is a real value, so the filter is
        always applied — see domain trap 4.
        """
        from .report_context import COA_SCOPE_SEPARATOR, MOTHER_COA_TOKEN
        from .domain import COA_SCOPE_FIELDS

        token = (self._param('coa_entity') or '').strip()
        if not token or token == MOTHER_COA_TOKEN:
            return {field: '' for field in COA_SCOPE_FIELDS}
        parts = token.split(COA_SCOPE_SEPARATOR)
        if len(parts) != len(COA_SCOPE_FIELDS):
            raise ValidationError('Invalid chart-of-accounts scope.')
        return dict(zip(COA_SCOPE_FIELDS, [part.strip() for part in parts]))

    # ── lookups ────────────────────────────────────────────────────────────
    def accounts(self, postable_only=False):
        from accounting.models import Account

        company_id = self._require_company()
        queryset = Account.objects.filter(company_id=company_id).filter(coa_scope_q(self._coa_scope()))
        if postable_only:
            # A header account groups sub-accounts; a ledger or statement filter that points at
            # one means "this head and everything under it", which is the report's job — but a
            # picker for a *posting* target must not offer it.
            queryset = queryset.filter(is_header=False)
        queryset = self._apply_id(queryset)
        search = self._search()
        if search:
            queryset = queryset.filter(Q(name__icontains=search) | Q(code__icontains=search))
        queryset = queryset.order_by('code', 'id').values('id', 'code', 'name', 'account_type')
        return self._paginate(queryset, lambda account: {
            'id': str(account['id']),
            'label': f"{account['code']} — {account['name']}" if account['code'] else account['name'],
            'account_type': account['account_type'],
        })

    def cost_centers(self):
        from cost_center.models import CostCenter

        company_id = self._require_company()
        queryset = self._apply_id(scope_to_company(CostCenter.objects.all(), company_id))
        project = self._param('project', 'project_code')
        if project:
            queryset = queryset.filter(cost_center_project=project)
        search = self._search()
        if search:
            queryset = queryset.filter(cost_center_name__icontains=search)
        queryset = queryset.order_by('cost_center_name').values(
            'id', 'cost_center_name', 'cost_center_project__short_name')
        return self._paginate(queryset, lambda cost_center: {
            'id': str(cost_center['id']),
            'label': (f"{cost_center['cost_center_name']} "
                      f"({cost_center['cost_center_project__short_name']})"
                      if cost_center['cost_center_project__short_name']
                      else cost_center['cost_center_name']),
        })

    def projects(self):
        from project_management.models import Project

        company_id = self._require_company()
        queryset = self._apply_id(
            scope_to_company(Project.objects.all(), company_id), 'project_code')
        search = self._search()
        if search:
            queryset = queryset.filter(
                Q(project_name__icontains=search) | Q(project_code__icontains=search)
                | Q(short_name__icontains=search))
        queryset = queryset.order_by('project_name').values(
            'project_code', 'project_name', 'short_name')
        return self._paginate(queryset, lambda project: {
            'id': project['project_code'],
            'label': (f"{project['project_name']} ({project['short_name']})"
                      if project['short_name'] else project['project_name']),
        })

    def parties(self):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity

        company_id = self._require_company()
        queryset = self._apply_id(SubsidiaryEntity.objects.filter(company_id=company_id))
        entity_type = self._param('entity_type')
        if entity_type:
            queryset = queryset.filter(entity_type=entity_type.upper())
        search = self._search()
        if search:
            queryset = queryset.filter(
                Q(display_name__icontains=search) | Q(code__icontains=search))
        queryset = queryset.order_by('entity_type', 'display_name').values(
            'id', 'code', 'display_name', 'entity_type')
        return self._paginate(queryset, lambda party: {
            'id': str(party['id']),
            'label': (f"{party['display_name']} ({party['code']})"
                      if party['code'] else party['display_name']),
            'entity_type': party['entity_type'],
        })

    def journals(self):
        from accounting.models import Journal

        company_id = self._require_company()
        queryset = self._apply_id(Journal.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            queryset = queryset.filter(Q(name__icontains=search) | Q(code__icontains=search))
        queryset = queryset.order_by('name').values('id', 'code', 'name', 'category')
        return self._paginate(queryset, lambda journal: {
            'id': str(journal['id']),
            'label': f"{journal['name']} ({journal['code']})" if journal['code'] else journal['name'],
            'category': journal['category'],
        })

    def bank_accounts(self):
        from accounting.bank_management.models import BankAccount

        company_id = self._require_company()
        queryset = self._apply_id(scope_to_company(BankAccount.objects.all(), company_id))
        search = self._search()
        if search:
            queryset = queryset.filter(
                Q(account_number__icontains=search) | Q(bank__name__icontains=search)
                | Q(branch__branch_name__icontains=search))
        queryset = queryset.order_by('bank__name', 'account_number').values(
            'id', 'account_number', 'bank__name', 'branch__branch_name', 'status')
        return self._paginate(queryset, lambda bank_account: {
            'id': str(bank_account['id']),
            'label': f"{bank_account['bank__name']} — {bank_account['account_number']}",
            'branch': bank_account['branch__branch_name'],
            'status': bank_account['status'],
        })

    def fiscal_periods(self):
        from accounting.models import FiscalPeriod

        company_id = self._require_company()
        queryset = self._apply_id(FiscalPeriod.objects.filter(fiscal_year__company_id=company_id))
        fiscal_year = self._param('fiscal_year')
        if fiscal_year:
            queryset = queryset.filter(fiscal_year=fiscal_year)
        search = self._search()
        if search:
            queryset = queryset.filter(name__icontains=search)
        queryset = queryset.order_by('-start_date').values(
            'id', 'name', 'start_date', 'end_date', 'status')
        return self._paginate(queryset, lambda period: {
            'id': str(period['id']),
            'label': f"{period['name']} ({period['start_date']} → {period['end_date']})",
            'status': period['status'],
        })


class AccountingReportLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the accounting reports hub's filter panel."""

    @property
    def utils(self):
        return AccountingReportLookupUtils(self.request)

    def _respond(self, handler, label):
        try:
            return Response(handler(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='accounts', permission_classes=[IsAuthenticated])
    def accounts(self, request):
        return self._respond(lambda: self.utils.accounts(), 'accounts')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='postable-accounts',
            permission_classes=[IsAuthenticated])
    def postable_accounts(self, request):
        return self._respond(lambda: self.utils.accounts(postable_only=True), 'accounts')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers',
            permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.cost_centers(), 'cost centers')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def projects(self, request):
        return self._respond(lambda: self.utils.projects(), 'projects')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='parties', permission_classes=[IsAuthenticated])
    def parties(self, request):
        return self._respond(lambda: self.utils.parties(), 'parties')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='journals', permission_classes=[IsAuthenticated])
    def journals(self, request):
        return self._respond(lambda: self.utils.journals(), 'voucher types')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='bank-accounts',
            permission_classes=[IsAuthenticated])
    def bank_accounts(self, request):
        return self._respond(lambda: self.utils.bank_accounts(), 'bank accounts')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fiscal-periods',
            permission_classes=[IsAuthenticated])
    def fiscal_periods(self, request):
        return self._respond(lambda: self.utils.fiscal_periods(), 'fiscal periods')
