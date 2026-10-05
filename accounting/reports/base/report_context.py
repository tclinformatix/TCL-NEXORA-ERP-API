"""
Shared request / company / period / filter plumbing for every accounting report.

One place resolves the company (and enforces the user's company permission), pins the chart of
accounts, turns a fiscal year or period into a date window, and scopes accounts, cost centres,
projects, parties, journals and bank accounts — so all accounting reports agree on those rules.
Mirrors ``procurement.reports.base.report_context`` / ``requisition_management.reports.base
.report_context``.

Every resolver raises ``ValidationError`` for an id that is unknown or belongs to another
company, rather than quietly filtering to nothing. A report that returns an empty page because
the user picked the wrong company is indistinguishable from one that returns an empty page
because there is genuinely no data, and only one of those is worth telling them about.

Domain-neutral formatting (numbers, dates, filenames) lives in ``report_engine.formatting`` and
is re-exported here so a report can do ``from ..base import fmt_date`` etc.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError

from accounting.models import Account, FiscalPeriod, FiscalYear, Journal
from accounting.bank_management.models import BankAccount
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
from cost_center.models import CostCenter
from project_management.models import Project
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from report_engine.formatting import (  # noqa: F401 - re-exported for report modules
    ZERO, QTY_DECIMALS, MONEY_DECIMALS, slug_part, build_report_filename,
    to_decimal, fmt_number, fmt_int, fmt_percent, fmt_date, parse_date, truthy,
)

from .domain import (
    COA_SCOPE_FIELDS, MOTHER_COA_LABEL, PROFIT_LOSS_TYPES, coa_scope_label, scope_to_company,
)

#: Detail levels the ``depth`` filter offers. ``0`` means "every level, down to the leaves".
DEPTH_CHOICES = {
    'summary': 1,
    'standard': 2,
    'detailed': 3,
    'full': 0,
}
DEFAULT_DEPTH = 'standard'

#: What a comparative column holds.
COMPARATIVE_CHOICES = ('none', 'prior_period', 'prior_year')
DEFAULT_COMPARATIVE = 'none'

#: A COA scope arrives from the frontend as one opaque dropdown value so the filter panel needs
#: no special case for it. Mother COA is the empty token.
COA_SCOPE_SEPARATOR = '|'
MOTHER_COA_TOKEN = 'mother'


def encode_coa_scope(coa_entity_type, coa_entity_id, reference_id):
    if not (coa_entity_type or coa_entity_id or reference_id):
        return MOTHER_COA_TOKEN
    return COA_SCOPE_SEPARATOR.join([coa_entity_type or '', coa_entity_id or '', reference_id or ''])


class AccountingReportContext:
    """
    Per-request helper shared by every accounting report util.

    Usage inside a report::

        ctx = AccountingReportContext(request)
        company = ctx.resolve_company(params)            # 400s if not permitted
        scope = ctx.resolve_coa_scope(params, company)   # pins one chart of accounts
        date_from, date_to = ctx.date_range(params, company)
    """

    def __init__(self, request):
        self.request = request
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    # ── company ─────────────────────────────────────────────────────────────
    def resolve_company(self, params):
        company_id = params.get('company_id') or params.get('company')
        if not company_id:
            raise ValidationError('company_id is required.')
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f'Company {company_id} not found.')
        return company

    def resolve_companies(self, params):
        """
        The company set a consolidated statement spans.

        ``companies`` is a comma-separated list from the multi-select; the primary ``company_id``
        is always included and always first, so a consolidated run degrades cleanly to a single
        company when nothing extra is picked. Every additional company is permission-checked
        exactly like the primary one.
        """
        primary = self.resolve_company(params)
        raw = params.get('companies') or ''
        extra_ids = [value.strip() for value in raw.split(',') if value.strip()]

        companies, seen = [primary], {str(primary.pk)}
        for company_id in extra_ids:
            if company_id in seen:
                continue
            SystemManager._check_user_company_permission(self.user_companies, company_id)
            company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
            if not company:
                raise ValidationError(f'Company {company_id} not found.')
            companies.append(company)
            seen.add(company_id)
        return companies

    # ── chart of accounts scope (domain trap 4) ─────────────────────────────
    @staticmethod
    def resolve_coa_scope(params, company):
        """
        Pin the run to exactly one chart of accounts.

        Defaults to the mother COA, which is what a company with a single chart always uses.
        Returns the dict :func:`~.domain.coa_scope_q` consumes, with ``coa_entity_name`` filled
        in for the report's parameters block.
        """
        token = (params.get('coa_entity') or '').strip()
        if not token or token == MOTHER_COA_TOKEN:
            return {field: '' for field in COA_SCOPE_FIELDS} | {'coa_entity_name': ''}

        parts = token.split(COA_SCOPE_SEPARATOR)
        if len(parts) != len(COA_SCOPE_FIELDS):
            raise ValidationError('Invalid chart-of-accounts scope.')
        scope = dict(zip(COA_SCOPE_FIELDS, [part.strip() for part in parts]))

        match = Account.objects.filter(company=company, **scope).first()
        if not match:
            raise ValidationError('Chart of accounts not found for the selected company.')
        scope['coa_entity_name'] = match.coa_entity_name or ''
        return scope

    @staticmethod
    def coa_scope_label(scope):
        return coa_scope_label(scope)

    @staticmethod
    def available_coa_scopes(company):
        """Every distinct chart of accounts a company runs, mother COA first."""
        rows = (Account.objects.filter(company=company)
                .values(*COA_SCOPE_FIELDS, 'coa_entity_name').distinct())
        scopes, seen = [], set()
        for row in rows:
            token = encode_coa_scope(
                row['coa_entity_type'], row['coa_entity_id'], row['reference_id'])
            if token in seen:
                continue
            seen.add(token)
            scopes.append({'id': token, 'name': coa_scope_label(row)})
        scopes.sort(key=lambda entry: (entry['name'] != MOTHER_COA_LABEL, entry['name']))
        return scopes

    # ── fiscal year / period ────────────────────────────────────────────────
    @staticmethod
    def company_fiscal_years(company):
        return FiscalYear.objects.filter(company=company).order_by('-start_date')

    def resolve_fiscal_year(self, params, company):
        year_id = params.get('fiscal_year')
        if not year_id:
            return None
        year = self.company_fiscal_years(company).filter(pk=year_id).first()
        if not year:
            raise ValidationError('Fiscal year not found for the selected company.')
        return year

    def resolve_period(self, params, company):
        period_id = params.get('fiscal_period')
        if not period_id:
            return None
        period = FiscalPeriod.objects.filter(
            pk=period_id, fiscal_year__company=company).select_related('fiscal_year').first()
        if not period:
            raise ValidationError('Fiscal period not found for the selected company.')
        return period

    @staticmethod
    def current_fiscal_year(company, on_date=None):
        """
        The fiscal year a report falls back to.

        The active year when one is flagged (``uniq_active_fy_per_company`` guarantees at most
        one), otherwise the year covering ``on_date``, otherwise the most recent. Returns None
        for a company with no fiscal calendar at all rather than raising — a date-range report
        does not need one.
        """
        years = AccountingReportContext.company_fiscal_years(company)
        active = years.filter(is_active=True).first()
        if active:
            return active
        covering = FiscalYear.find_year_for_date(company=company, on_date=on_date or date.today())
        return covering or years.first()

    # ── dates ───────────────────────────────────────────────────────────────
    def date_range(self, params, company, default_days=None):
        """
        The reporting window, resolved from whichever filter the user actually set.

        Precedence, most specific first: an explicit fiscal **period** wins, then a fiscal
        **year**, then free ``date_from``/``date_to``, then the current fiscal year, then a
        trailing window. A user who picks a period and leaves a stale date in the panel gets the
        period they asked for.
        """
        period = self.resolve_period(params, company)
        if period:
            return period.start_date, period.end_date

        year = self.resolve_fiscal_year(params, company)
        if year:
            return year.start_date, year.end_date

        date_to = parse_date(params.get('date_to'), 'date_to')
        date_from = parse_date(params.get('date_from'), 'date_from')
        if date_from and date_to:
            if date_from > date_to:
                raise ValidationError("'date_from' cannot be after 'date_to'.")
            return date_from, date_to

        current = self.current_fiscal_year(company, on_date=date_to or date_from)
        if current and not (date_from or date_to):
            return current.start_date, current.end_date

        date_to = date_to or (current.end_date if current else date.today())
        if not date_from:
            date_from = (current.start_date if current
                         else date_to - timedelta(days=default_days or 365))
        if date_from > date_to:
            raise ValidationError("'date_from' cannot be after 'date_to'.")
        return date_from, date_to

    def as_of(self, params, company, field='as_of_date'):
        """
        The single date a position-style report (balance sheet, ageing, trial balance as-at)
        states its figures at. Falls back to the reporting window's end so a user who set only a
        period still gets a sensible balance sheet.
        """
        explicit = parse_date(params.get(field), field)
        if explicit:
            return explicit
        _, date_to = self.date_range(params, company)
        return date_to

    @staticmethod
    def comparative_range(params, date_from, date_to):
        """
        The window a comparative column covers, or ``(None, None)`` when none was asked for.

        ``prior_period`` is the immediately preceding window of the same length, ending the day
        before this one starts. ``prior_year`` is the same window shifted back one year, which is
        the comparison a statutory statement prints.
        """
        mode = AccountingReportContext.comparative(params)
        if mode == 'none' or not (date_from and date_to):
            return None, None
        if mode == 'prior_period':
            span = (date_to - date_from).days
            prior_to = date_from - timedelta(days=1)
            return prior_to - timedelta(days=span), prior_to
        return _shift_year(date_from), _shift_year(date_to)

    @staticmethod
    def comparative(params):
        mode = (params.get('comparative') or DEFAULT_COMPARATIVE).strip().lower()
        if mode not in COMPARATIVE_CHOICES:
            raise ValidationError(f"'comparative' must be one of {sorted(COMPARATIVE_CHOICES)}.")
        return mode

    # ── presentation options ────────────────────────────────────────────────
    @staticmethod
    def depth(params):
        """The detail level as a number of levels; ``0`` means every level."""
        value = (params.get('depth') or DEFAULT_DEPTH).strip().lower()
        if value in DEPTH_CHOICES:
            return DEPTH_CHOICES[value]
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            raise ValidationError(f"'depth' must be one of {sorted(DEPTH_CHOICES)} or a number.")

    @staticmethod
    def include_zero(params):
        return truthy(params.get('include_zero'))

    @staticmethod
    def include_unposted(params):
        return truthy(params.get('include_unposted'))

    # ── accounts and dimensions ─────────────────────────────────────────────
    def resolve_account(self, params, company, scope, key='account', required=False):
        account_id = params.get(key)
        if not account_id:
            if required:
                raise ValidationError(f"'{key}' is required for this report.")
            return None
        from .domain import coa_scope_q
        account = (Account.objects.filter(company=company)
                   .filter(coa_scope_q(scope)).filter(pk=account_id).first())
        if not account:
            raise ValidationError('Account not found in the selected chart of accounts.')
        return account

    @staticmethod
    def resolve_account_types(params):
        raw = params.get('account_type') or ''
        types = [value.strip().upper() for value in raw.split(',') if value.strip()]
        return types or None

    @staticmethod
    def company_cost_centers(company):
        return scope_to_company(CostCenter.objects.all(), company)

    def resolve_cost_center(self, params, company):
        cost_center_id = params.get('cost_center')
        if not cost_center_id:
            return None
        cost_center = self.company_cost_centers(company).filter(pk=cost_center_id).first()
        if not cost_center:
            raise ValidationError('Cost center not found for the selected company.')
        return cost_center

    @staticmethod
    def company_projects(company):
        return scope_to_company(Project.objects.all(), company)

    def resolve_project(self, params, company):
        project_id = params.get('project') or params.get('project_code')
        if not project_id:
            return None
        project = self.company_projects(company).filter(pk=project_id).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project

    @staticmethod
    def company_parties(company):
        return SubsidiaryEntity.objects.filter(company=company)

    def resolve_subsidiary_entity(self, params, company, required=False):
        entity_id = params.get('subsidiary_entity') or params.get('party')
        if not entity_id:
            if required:
                raise ValidationError("'subsidiary_entity' is required for this report.")
            return None
        entity = self.company_parties(company).filter(pk=entity_id).first()
        if not entity:
            raise ValidationError('Party not found for the selected company.')
        return entity

    @staticmethod
    def entity_type(params):
        value = (params.get('entity_type') or '').strip().upper()
        return value or None

    def resolve_journal(self, params, company):
        journal_id = params.get('journal')
        if not journal_id:
            return None
        journal = Journal.objects.filter(company=company, pk=journal_id).first()
        if not journal:
            raise ValidationError('Voucher type not found for the selected company.')
        return journal

    def resolve_bank_account(self, params, company, required=False):
        account_id = params.get('bank_account')
        if not account_id:
            if required:
                raise ValidationError("'bank_account' is required for this report.")
            return None
        bank_account = (scope_to_company(BankAccount.objects.all(), company)
                        .select_related('bank', 'branch', 'tagged_ledger_account', 'currency')
                        .filter(pk=account_id).first())
        if not bank_account:
            raise ValidationError('Bank account not found for the selected company.')
        return bank_account

    # ── convenience for the P&L-derived equity lines (domain trap 5) ────────
    @staticmethod
    def profit_loss_account_ids(company, scope):
        from .domain import coa_scope_q
        return list(
            Account.objects.filter(company=company, account_type__in=PROFIT_LOSS_TYPES)
            .filter(coa_scope_q(scope)).values_list('id', flat=True)
        )


def _shift_year(value):
    """One calendar year earlier, stepping 29 February back to the 28th rather than erroring."""
    try:
        return value.replace(year=value.year - 1)
    except ValueError:
        return value.replace(year=value.year - 1, day=28)
