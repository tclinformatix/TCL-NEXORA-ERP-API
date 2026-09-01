"""
Shared request / company / filter plumbing for every project_management report.

One place resolves the company (and enforces the user's company permission),
resolves a project and every dimension a project report can be sliced by, and
parses the date window — so every report in this module agrees on those rules.
Mirrors ``requisition_management.reports.base.report_context``.

Domain-neutral formatting (numbers, dates, filenames) lives in
``report_engine.formatting`` and is re-exported here, so a report can keep doing
``from ..base import fmt_number`` exactly as before. It used to be *redefined*
in this file, three decimal places and all; the copy is gone rather than kept in
sync by hand.

Location scoping is this module's own wrinkle: ``Project.project_location`` is
checked against the user's permitted locations on every project resolution, so a
user who can see a company still only reports on the sites they are assigned to.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError

from accounting.models import Account
from cost_center.models import CostCenter
from inventory_management.models import Item, ItemCategory, ItemSubCategory
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from project_management.models import Project, ProjectWorks, WorkBreakdown, WorkType
from project_management.planning_and_forecasting.models import Contract

from report_engine.formatting import (  # noqa: F401 - re-exported for existing imports
    ZERO, QTY_DECIMALS, MONEY_DECIMALS, slug_part, build_report_filename,
    to_decimal, fmt_number, fmt_int, fmt_percent, fmt_date, parse_date, truthy,
)

from .domain import scope_to_company
from .hierarchy import descendant_ids

# What "date" means for a project report — the ORM field each basis reads,
# relative to the *fact* being reported (a journal line, an issue, a bill).
# A report declares which of these it understands; `date_basis` only validates
# against the ones passed in, because "approved date" is meaningless on a GL
# line and "posting date" is meaningless on a requisition.
PROJECT_DATE_BASES = {
    'transaction': 'Transaction / Document Date',
    'posting': 'GL Posting Date',
    'created': 'Created Date',
    'approved': 'Approved Date',
}
DEFAULT_DATE_BASIS = 'transaction'

#: How a detail table may be banded. Each report declares the subset it supports.
GROUP_BY_OPTIONS = {
    'project': 'Project only',
    'project-work': 'Project ▸ Project Work',
    'project-work-wbs': 'Project ▸ Project Work ▸ Work Breakdown',
    'project-worktype-wbs': 'Project ▸ Work Type ▸ Work Breakdown',
    'project-account': 'Project ▸ Account (what it was spent on)',
    'project-costcenter-account': 'Project ▸ Cost Center ▸ Account',
    'project-cost-type': 'Project ▸ Cost Type',
    'project-category-item': 'Project ▸ Item Category ▸ Item',
    'project-vendor': 'Project ▸ Vendor',
    'project-month': 'Project ▸ Month',
}


class ProjectReportContext:
    """
    Per-request helper shared by every project_management report util.

    Usage inside a report::

        ctx = ProjectReportContext(request)
        company = ctx.resolve_company(params)          # 400s if not permitted
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
    """

    def __init__(self, request):
        self.request = request
        access = UserAccessServiceUtils(request)
        self.user_company, self.user_companies = access.get_user_company()
        self.user_locations = access.get_user_location()[1]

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

    # ── project ─────────────────────────────────────────────────────────────
    def company_projects(self, company):
        """Every project this user may report on in this company — company via
        ``project_type`` (Project has no direct company FK) and location via the
        user's assignment."""
        return scope_to_company(Project.objects.all(), company).filter(
            project_location__in=self.user_locations,
        )

    def resolve_project(self, params, company):
        project_code = (params.get('project') or params.get('project_code')
                        or params.get('project_id'))
        if not project_code:
            return None
        project = self.company_projects(company).select_related(
            'project_type', 'project_location', 'manager').filter(pk=project_code).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project

    def require_project(self, params, company):
        """For reports that are meaningless portfolio-wide (a P&L statement, a
        scorecard). Distinct from `resolve_project` so the catalogue can mark
        the filter ``required`` and the error names the report's own need."""
        project = self.resolve_project(params, company)
        if project is None:
            raise ValidationError('A project must be selected for this report.')
        return project

    # ── the three hierarchies ───────────────────────────────────────────────
    # Each resolver returns (object, id_list). `id_list` is the node plus its
    # whole subtree unless `include_descendants=false`, so filtering on a parent
    # node reports the branch rather than the single row a user never means.

    def resolve_project_work(self, params, company, project=None):
        work_id = params.get('project_work') or params.get('project_work_id')
        if not work_id:
            return None, None
        queryset = scope_to_company(ProjectWorks.objects.all(), company)
        if project is not None:
            queryset = queryset.filter(project=project)
        work = queryset.select_related('project', 'parent_work').filter(pk=work_id).first()
        if not work:
            raise ValidationError('Project work not found for the selected company/project.')
        return work, self._with_descendants(params, ProjectWorks, work.pk, 'parent_work')

    def resolve_work_type(self, params, company, project=None):
        work_type_id = params.get('work_type') or params.get('work_type_id')
        if not work_type_id:
            return None
        queryset = scope_to_company(WorkType.objects.all(), company)
        if project is not None:
            queryset = queryset.filter(project=project)
        work_type = queryset.select_related('project').filter(pk=work_type_id).first()
        if not work_type:
            raise ValidationError('Work type not found for the selected company/project.')
        return work_type

    def resolve_work_breakdown(self, params, company, project=None):
        wbs_id = params.get('work_breakdown') or params.get('work_breakdown_id')
        if not wbs_id:
            return None, None
        queryset = scope_to_company(WorkBreakdown.objects.all(), company)
        if project is not None:
            queryset = queryset.filter(work_type__project=project)
        node = queryset.select_related('work_type', 'parent').filter(pk=wbs_id).first()
        if not node:
            raise ValidationError('Work breakdown not found for the selected company/project.')
        return node, self._with_descendants(params, WorkBreakdown, node.pk, 'parent')

    @staticmethod
    def _with_descendants(params, model, root_id, parent_field):
        """Default is the whole branch — a user picking a parent node almost
        never means "this one row and none of its children"."""
        raw = params.get('include_descendants')
        if raw is not None and not truthy(raw):
            return [root_id]
        return descendant_ids(model, [root_id], parent_field)

    # ── finance dimensions ──────────────────────────────────────────────────
    @staticmethod
    def project_cost_centers(company, project=None):
        queryset = CostCenter.objects.filter(company=company, is_active=True)
        if project is not None:
            queryset = queryset.filter(cost_center_project=project)
        return queryset

    def resolve_cost_center(self, params, company, project=None):
        cost_center_id = params.get('cost_center') or params.get('cost_center_id')
        if not cost_center_id:
            return None
        cost_center = self.project_cost_centers(company, project).filter(
            pk=cost_center_id).first()
        if not cost_center:
            raise ValidationError('Cost center not found for the selected company/project.')
        return cost_center

    @staticmethod
    def resolve_account(params, company):
        account_id = params.get('account') or params.get('account_id')
        if not account_id:
            return None
        account = Account.objects.filter(pk=account_id, company=company).first()
        if not account:
            raise ValidationError('Account not found for the selected company.')
        return account

    @staticmethod
    def resolve_account_types(params):
        raw = params.get('account_type') or params.get('account_types')
        if not raw:
            return None
        valid = {value for value, _ in Account.ACCOUNT_TYPES}
        chosen = [part.strip().upper() for part in str(raw).split(',') if part.strip()]
        unknown = [value for value in chosen if value not in valid]
        if unknown:
            raise ValidationError(f"Unknown account type(s): {', '.join(unknown)}.")
        return chosen

    @staticmethod
    def resolve_contract(params, company, project=None):
        contract_id = params.get('contract') or params.get('contract_id')
        if not contract_id:
            return None
        queryset = Contract.objects.filter(company=company)
        if project is not None:
            queryset = queryset.filter(project=project)
        contract = queryset.select_related('project', 'cost_center').filter(
            pk=contract_id).first()
        if not contract:
            raise ValidationError('Contract not found for the selected company/project.')
        return contract

    # ── item / vendor / people ──────────────────────────────────────────────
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
        category_id = params.get('item_category') or params.get('category')
        if not category_id:
            return None
        category = ItemCategory.objects.filter(pk=category_id, company=company).first()
        if not category:
            raise ValidationError('Item category not found for the selected company.')
        return category

    @staticmethod
    def resolve_item_subcategory(params, company):
        subcategory_id = params.get('item_subcategory') or params.get('subcategory')
        if not subcategory_id:
            return None
        subcategory = ItemSubCategory.objects.filter(
            pk=subcategory_id, category__company=company).first()
        if not subcategory:
            raise ValidationError('Item sub-category not found for the selected company.')
        return subcategory

    @staticmethod
    def resolve_vendor(params, company):
        vendor_id = params.get('vendor') or params.get('supplier')
        if not vendor_id:
            return None
        vendor = Supplier.objects.filter(pk=vendor_id, company=company).first()
        if not vendor:
            raise ValidationError('Vendor not found for the selected company.')
        return vendor

    @staticmethod
    def resolve_employee(params, company, key='employee'):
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
    def date_range(params, default_days=90):
        """
        ``date_from`` / ``date_to`` with a default window, so a project report is
        never accidentally run over the whole history of a multi-year project.
        """
        date_to = parse_date(params.get('date_to'), 'date_to') or date.today()
        date_from = parse_date(params.get('date_from'), 'date_from')
        if date_from is None:
            date_from = date_to - timedelta(days=default_days)
        if date_from > date_to:
            raise ValidationError("'date_from' cannot be after 'date_to'.")
        return date_from, date_to

    @staticmethod
    def date_basis(params, allowed=('transaction',)):
        """
        Which date column the period filters against. ``allowed`` is the subset
        this particular report can actually honour — an unlisted basis is
        rejected rather than silently falling back, because a report quietly
        filtering on a different date than the user picked is worse than a 400.
        """
        basis = (params.get('date_basis') or allowed[0]).strip().lower()
        if basis not in allowed:
            raise ValidationError(f"'date_basis' must be one of {sorted(allowed)}.")
        return basis

    # ── flags ───────────────────────────────────────────────────────────────
    @staticmethod
    def group_by(params, allowed, default=None):
        chosen = (params.get('group_by') or default or allowed[0]).strip().lower()
        if chosen not in allowed:
            raise ValidationError(f"'group_by' must be one of {sorted(allowed)}.")
        return chosen

    @staticmethod
    def include_unposted(params):
        """Draft journals are excluded by default — an unposted voucher is not
        yet a cost, and including it would overstate every financial report."""
        return truthy(params.get('include_unposted'))

    @staticmethod
    def include_draft(params):
        return truthy(params.get('include_draft'))

    @staticmethod
    def include_zero(params):
        return truthy(params.get('include_zero'))

    @staticmethod
    def include_unassigned(params):
        """Spend on a cost center with no project is untaggable, not absent.
        Reports show it in an "Unassigned" bucket by default rather than
        quietly dropping it — see ``project_scope`` for why the gap exists."""
        raw = params.get('include_unassigned')
        return True if raw is None else truthy(raw)

    @staticmethod
    def flag(params, key, default=False):
        """A boolean filter that is not one of the named ones above. ``default``
        applies only when the parameter is absent — an explicitly-sent ``false``
        always wins, so a user can turn a default-on flag off."""
        raw = params.get(key)
        return default if raw is None else truthy(raw)

    @staticmethod
    def search(params):
        return (params.get('search') or '').strip()
