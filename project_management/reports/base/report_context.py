"""
Shared request / company / filter plumbing for every project_management report.

One place resolves the company (and enforces the user's company permission),
resolves a project, and formats numbers/dates — so every report in this module
agrees on those rules. Mirrors ``inventory_management/reports/base/report_context.py``.
"""

import re
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.timezone import localtime, now

from snapshot.models import CompanyModelSnapShot
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from project_management.models import Project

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


class ProjectReportContext:
    """
    Per-request helper shared by every project_management report util.

    Usage inside a report::

        ctx = ProjectReportContext(request)
        company = ctx.resolve_company(params)          # 400s if not permitted
        project = ctx.resolve_project(params, company)
    """

    def __init__(self, request):
        self.request = request
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()
        self.user_locations = UserAccessServiceUtils(request).get_user_location()[1]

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

    # ── project (Project has no direct company FK — reached via project_type) ─
    def resolve_project(self, params, company):
        project_code = params.get('project_code') or params.get('project')
        if not project_code:
            return None
        project = Project.objects.filter(
            pk=project_code, project_type__company=company,
            project_location__in=self.user_locations,
        ).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project
