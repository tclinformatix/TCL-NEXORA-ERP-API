"""
Shared request / company / filter plumbing for every inventory report.

One place resolves the company (and enforces the user's company permission),
scopes warehouses, parses the date range, formats numbers, and builds the
download filename — so all twenty reports agree on those rules.
"""

import re
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.timezone import localtime, now

from snapshot.models import CompanyModelSnapShot
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from inventory_management.models import Item, ItemCategory
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import Project

from .domain import scope_to_company

ZERO = Decimal('0')

# House convention: three decimal places everywhere (ModelSettings.DECIMAL_PLACES).
QTY_DECIMALS = 3
MONEY_DECIMALS = 3

_SLUG_RE = re.compile(r'[^A-Za-z0-9]+')


def slug_part(value, fallback=''):
    """Filename-safe token: 'Tanvir Constructions Ltd.' -> 'Tanvir-Constructions-Ltd'."""
    text = _SLUG_RE.sub('-', str(value or '')).strip('-')
    return text or fallback


def build_report_filename(company, report_name):
    """
    House download-name convention:
    ``{company_short_name}-{report_name}-{YYYYMMDD-HHMMSS}``

    ``company_short_name`` is nullable on the snapshot, so fall back to the full
    company name and finally to NEXORA. The stamp is server-local time, i.e. the
    moment the user downloaded the report.
    """
    short = ''
    if company is not None:
        short = getattr(company, 'company_short_name', '') or getattr(company, 'company_name', '')
    stamp = localtime(now()).strftime('%Y%m%d-%H%M%S')
    return f"{slug_part(short, 'NEXORA')}-{slug_part(report_name, 'Report')}-{stamp}"


# ── number / date formatting shared by both renderers ────────────────────────

def to_decimal(value, default=ZERO):
    if value is None or value == '':
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return default


def fmt_number(value, decimals=QTY_DECIMALS):
    """Accounting-style thousands separators, e.g. 1,342.000. '' for blanks."""
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_int(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value if value is not None else '')


def fmt_percent(value, decimals=1):
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}%"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_date(value, pattern='%d %b %Y'):
    if not value:
        return ''
    if isinstance(value, datetime):
        value = localtime(value)
    try:
        return value.strftime(pattern)
    except AttributeError:
        return str(value)


def parse_date(value, field='date'):
    """Accept 'YYYY-MM-DD' (the shape every frontend filter sends). None passes through."""
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    for pattern in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value).strip(), pattern).date()
        except ValueError:
            continue
    raise ValidationError(f"'{field}' must be a valid date (YYYY-MM-DD).")


def truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


class InventoryReportContext:
    """
    Per-request helper shared by every inventory report util.

    Usage inside a report::

        ctx = InventoryReportContext(request)
        company = ctx.resolve_company(params)          # 400s if not permitted
        warehouse = ctx.resolve_warehouse(params, company)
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

    # ── warehouse (no direct company FK — see reports.base.domain) ───────────
    @staticmethod
    def company_warehouses(company_id):
        """
        Both of a warehouse's ownership routes are nullable, so the scope is
        their union — scoping through ``project`` alone drops a project-less
        central warehouse and everything stored in it.
        """
        return scope_to_company(Warehouse.objects.all(), company_id)

    def resolve_warehouse(self, params, company, project=None):
        """
        ``project`` (when given) restricts the warehouse to that project's own
        warehouses, so a warehouse picked for another project — or the
        selected company's project-less/cost-centre warehouses — 404s here
        rather than silently reporting on the wrong site.
        """
        warehouse_id = params.get('warehouse') or params.get('warehouse_id')
        if not warehouse_id:
            return None
        queryset = self.company_warehouses(company.id)
        if project is not None:
            queryset = queryset.filter(project=project)
        warehouse = queryset.filter(pk=warehouse_id).first()
        if not warehouse:
            message = ('Warehouse not found for the selected project.' if project is not None else
                       'Warehouse not found for the selected company.')
            raise ValidationError(message)
        return warehouse

    # ── project (Warehouse.project — nullable; not every warehouse has one) ──
    @staticmethod
    def resolve_project(params, company):
        project_code = params.get('project') or params.get('project_id') or params.get('project_code')
        if not project_code:
            return None
        project = Project.objects.filter(
            pk=project_code, project_type__company=company).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project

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
    def resolve_category(params, company):
        category_id = params.get('category') or params.get('category_id')
        if not category_id:
            return None
        category = ItemCategory.objects.filter(pk=category_id, company=company).first()
        if not category:
            raise ValidationError('Item category not found for the selected company.')
        return category

    # ── dates ───────────────────────────────────────────────────────────────
    @staticmethod
    def as_of(params, field='as_of_date'):
        """A point-in-time report's cut-off. Defaults to today."""
        return parse_date(params.get(field), field) or date.today()

    @staticmethod
    def date_range(params, default_days=30):
        """
        ``date_from`` / ``date_to`` with a sensible default window so a report is
        never accidentally run over the entire ledger.
        """
        date_to = parse_date(params.get('date_to'), 'date_to') or date.today()
        date_from = parse_date(params.get('date_from'), 'date_from')
        if date_from is None:
            date_from = date_to - timedelta(days=default_days)
        if date_from > date_to:
            raise ValidationError("'date_from' cannot be after 'date_to'.")
        return date_from, date_to
