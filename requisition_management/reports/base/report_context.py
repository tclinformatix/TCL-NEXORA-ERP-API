"""
Shared request / company / filter plumbing for every requisition report.

One place resolves the company (and enforces the user's company permission),
scopes projects/cost-centres/stores, parses the date range and status filter,
and builds the download filename — so all requisition reports agree on those
rules. Mirrors ``inventory_management.reports.base.report_context``.

Domain-neutral formatting (numbers, dates, filenames) lives in
``report_engine.formatting`` and is re-exported here so a report can do
``from .report_context import fmt_date`` etc.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError

from cost_center.models import CostCenter
from inventory_management.models import Item, ItemCategory, ItemSubCategory
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import Project, ProjectWorks
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from requisition_management.models import Requisition

from report_engine.formatting import (  # noqa: F401 - re-exported for existing imports
    ZERO, QTY_DECIMALS, MONEY_DECIMALS, slug_part, build_report_filename,
    to_decimal, fmt_number, fmt_int, fmt_percent, fmt_date, parse_date, truthy,
)

from .domain import scope_to_company

# Requisition.requisition_status values that represent a real commitment
# (mirrors BudgetUtils.COMMITTED_REQUISITION_STATUSES). DRAFT is excluded by
# default — a draft is not yet a demand on anything and including it would
# overstate every register unless a report explicitly asks for it.
COMMITTED_STATUSES = ('SUBMITTED', 'APPROVED', 'RECIEVED')

# What "date" means for a requisition report — the ORM field each basis reads.
DATE_BASIS_FIELDS = {
    'created': 'created_at__date',
    'submitted': 'submitted_at__date',
    'approved': 'requisition_approval_date__date',
    'required_by': 'required_by_date',
}
DEFAULT_DATE_BASIS = 'created'


class RequisitionReportContext:
    """
    Per-request helper shared by every requisition report util.

    Usage inside a report::

        ctx = RequisitionReportContext(request)
        company = ctx.resolve_company(params)          # 400s if not permitted
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
    """

    def __init__(self, request):
        self.request = request
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    # ── company ─────────────────────────────────────────────────────────────
    def resolve_company(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('company_id is required.')
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f'Company {company_id} not found.')
        return company

    # ── base queryset ──────────────────────────────────────────────────────
    @staticmethod
    def base_queryset(company):
        """Every requisition report starts here — scoped, with the joins a
        detail row typically needs already loaded."""
        return scope_to_company(Requisition.objects.all(), company).select_related(
            'project', 'cost_center', 'from_store', 'to_store',
            'requested_by', 'created_by', 'last_updated_by', 'submitted_by',
            'requisition_approved_by', 'rejected_by',
        )

    # ── project / project work / cost centre / store ─────────────────────────
    @staticmethod
    def company_projects(company):
        return scope_to_company(Project.objects.all(), company)

    def resolve_project(self, params, company):
        project_id = params.get('project') or params.get('project_id') or params.get('project_code')
        if not project_id:
            return None
        project = self.company_projects(company).filter(pk=project_id).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project

    @staticmethod
    def resolve_project_work(params, company, project=None):
        project_work_id = params.get('project_work') or params.get('project_work_id')
        if not project_work_id:
            return None
        queryset = scope_to_company(ProjectWorks.objects.all(), company)
        if project is not None:
            queryset = queryset.filter(project=project)
        project_work = queryset.filter(pk=project_work_id).first()
        if not project_work:
            raise ValidationError('Project work not found for the selected company/project.')
        return project_work

    @staticmethod
    def resolve_cost_center(params, company):
        cost_center_id = params.get('cost_center') or params.get('cost_center_id')
        if not cost_center_id:
            return None
        cost_center = scope_to_company(CostCenter.objects.all(), company).filter(pk=cost_center_id).first()
        if not cost_center:
            raise ValidationError('Cost center not found for the selected company.')
        return cost_center

    @staticmethod
    def company_stores(company):
        """Both of a warehouse's ownership routes are nullable — see
        ``reports.base.domain.WAREHOUSE``."""
        return scope_to_company(Warehouse.objects.all(), company)

    def resolve_store(self, params, company):
        store_id = params.get('store') or params.get('warehouse') or params.get('warehouse_id')
        if not store_id:
            return None
        store = self.company_stores(company).filter(pk=store_id).first()
        if not store:
            raise ValidationError('Store not found for the selected company.')
        return store

    # ── item / category ────────────────────────────────────────────────────
    @staticmethod
    def resolve_item(params, company):
        item_id = params.get('item') or params.get('item_id')
        if not item_id:
            return None
        item = Item.objects.filter(pk=item_id, company=company).select_related(
            'base_uom', 'sub_category__category').first()
        if not item:
            raise ValidationError('Item not found for the selected company.')
        return item

    @staticmethod
    def resolve_item_category(params, company):
        category_id = params.get('item_category') or params.get('category') or params.get('category_id')
        if not category_id:
            return None
        category = ItemCategory.objects.filter(pk=category_id, company=company).first()
        if not category:
            raise ValidationError('Item category not found for the selected company.')
        return category

    @staticmethod
    def resolve_item_subcategory(params, company):
        subcategory_id = params.get('item_subcategory') or params.get('subcategory') or params.get('subcategory_id')
        if not subcategory_id:
            return None
        subcategory = ItemSubCategory.objects.filter(pk=subcategory_id, category__company=company).first()
        if not subcategory:
            raise ValidationError('Item sub-category not found for the selected company.')
        return subcategory

    # ── people ──────────────────────────────────────────────────────────────
    @staticmethod
    def resolve_employee(params, company, key='requester'):
        employee_id = params.get(key) or params.get(f'{key}_id')
        if not employee_id:
            return None
        employee = EmployeeModelSnapshot.objects.filter(
            pk=employee_id, company_reference_id=company.reference_id).first()
        if not employee:
            raise ValidationError(f'Employee not found for the selected company ({key}).')
        return employee

    # ── dates ───────────────────────────────────────────────────────────────
    @staticmethod
    def as_of(params, field='as_of_date'):
        return parse_date(params.get(field), field) or date.today()

    @staticmethod
    def date_range(params, default_days=30):
        """
        ``date_from`` / ``date_to`` with a sensible default window so a report
        is never accidentally run over the entire history.
        """
        date_to = parse_date(params.get('date_to'), 'date_to') or date.today()
        date_from = parse_date(params.get('date_from'), 'date_from')
        if date_from is None:
            date_from = date_to - timedelta(days=default_days)
        if date_from > date_to:
            raise ValidationError("'date_from' cannot be after 'date_to'.")
        return date_from, date_to

    @staticmethod
    def date_basis(params):
        """
        Which date column a report's period filters against. Defaults to
        ``created`` — the one date every requisition, including a still-DRAFT
        one, always has.
        """
        basis = (params.get('date_basis') or DEFAULT_DATE_BASIS).strip().lower()
        if basis not in DATE_BASIS_FIELDS:
            raise ValidationError(
                f"'date_basis' must be one of {sorted(DATE_BASIS_FIELDS)}.")
        return basis

    @staticmethod
    def date_basis_field(basis):
        return DATE_BASIS_FIELDS[basis]

    # ── status ──────────────────────────────────────────────────────────────
    @staticmethod
    def status_filter(params):
        """
        A single explicit ``status`` filter wins outright. Otherwise a
        register defaults to the committed lifecycle (SUBMITTED / APPROVED /
        RECIEVED / REJECTED) and only pulls in DRAFT when ``include_draft`` is
        truthy — a draft is not yet a demand on anything.
        """
        status = params.get('status')
        if status:
            return [status]
        statuses = list(COMMITTED_STATUSES) + ['REJECTED']
        if truthy(params.get('include_draft')):
            statuses.append('DRAFT')
        return statuses
