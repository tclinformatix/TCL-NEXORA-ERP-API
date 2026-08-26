"""
One place that knows how the accounting domain is actually shaped.

Mirrors ``procurement.reports.base.domain`` / ``inventory_management.reports.base.domain`` —
see those modules' docstrings for the pattern. Five facts here are traps that produce
*silently wrong numbers* rather than errors:

1. **A balance sums ``BALANCE_STATUSES``, never ``POSTED`` alone.** A reversal posts a mirror
   voucher (status POSTED, debits and credits swapped) and flips the original to REVERSED. Both
   must be summed for the pair to net to zero — count only POSTED and the mirror is included
   while the original is dropped, leaving a phantom balance of exactly the reversed amount on
   every account the voucher touched. ``accounting.constants.BALANCE_STATUSES`` is the canonical
   home; :func:`balance_statuses` is the only thing a report should call.

2. **``Account.normal_balance`` is frequently the empty string.** It defaults to ``''`` and only
   ``TemplateAccount._NORMAL_BALANCE_MAP`` ever derives it, so a chart built any other way has it
   blank. Never drive Dr/Cr presentation from it — use :func:`normal_balance_of`, which derives
   from ``account_type`` and falls back to the stored value only for an unknown type.

3. **``account_type`` carries eight values across two overlapping schemes** —
   ``ASSET/LIABILITY/EQUITY/REVENUE/EXPENSE`` *and* ``EQUITY & LIABILITIES/INCOME/EXPENDITURE``
   (see ``Account.ACCOUNT_TYPE_PREFIXES``, which assigns all eight a distinct root code). A
   statement that maps only one scheme silently drops every account classified under the other.
   :data:`BALANCE_SHEET_TYPES` / :data:`PROFIT_LOSS_TYPES` cover both.

4. **Multi-COA: scope on the four-tuple** ``(company, coa_entity_type, coa_entity_id,
   reference_id)``. A company may run a mother COA plus a per-branch/project/sister-concern COA;
   ``JournalLine.clean()`` enforces that an entry and its accounts share the context, but nothing
   stops a *report* from summing both at once and double-counting every synced account. Mother
   COA is all-blank — and blank is a legitimate value, so the filter must always be applied, never
   skipped when the values are empty. Use :func:`coa_scope_q`.

5. **There is no fiscal-period close service and no year-end close.** ``FiscalPeriod.status`` is
   only ever read by ``PostingEngine._ensure_period_open``; nothing rolls a year's profit into
   retained earnings. So equity on a Balance Sheet is *incomplete as stored* and must be
   completed by the report: see :func:`retained_earnings_split`. Every Balance Sheet carries a
   note saying so.

Reports must scope with :func:`scope_to_company` rather than hand-writing ``filter(company=…)``:
an unregistered model raises instead of guessing.
"""

from decimal import Decimal

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Q

from accounting.constants import BALANCE_STATUSES
from accounting.models import (
    Account, FiscalPeriod, FiscalYear, Journal, JournalEntry, JournalLine,
)
from accounting.bank_management.models import Bank, BankAccount, BankTransaction
from accounting.subsidiary_ledger_management.models import AccountSubLedgerPolicy, SubsidiaryEntity
from cost_center.models import CostCenter
from project_management.models import Project

ZERO = Decimal('0')

DIRECT = ('company',)


def via(lookups, relation):
    """The same scope reached through a relation: ``via(ENTRY, 'entry')``."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


# A cost centre belongs to a company either directly (nullable) or through the project it was
# raised for (also nullable) — union both rather than trust one. Identical to the requisition,
# inventory and procurement domain modules.
PROJECT = ('project_type__company',)
COST_CENTER = DIRECT + via(PROJECT, 'cost_center_project')

ENTRY = DIRECT
FISCAL_PERIOD = ('fiscal_year__company',)

#: model -> the lookups whose union scopes it to a company.
COMPANY_LOOKUPS = {
    Account: DIRECT,
    Journal: DIRECT,
    JournalEntry: ENTRY,
    JournalLine: via(ENTRY, 'entry'),
    FiscalYear: DIRECT,
    FiscalPeriod: FISCAL_PERIOD,
    # Currency is deliberately absent: its company FK is nullable and is its only route, so a
    # currency row created without one would be dropped silently. No report scopes currencies
    # today, and company_lookups() raising ImproperlyConfigured is a better answer for the first
    # one that tries than a scope that quietly loses rows.
    SubsidiaryEntity: DIRECT,
    AccountSubLedgerPolicy: DIRECT,
    Bank: DIRECT,
    # BankAccount carries a denormalised company FK populated in save() from bank.company,
    # deliberately, for fast scoping — but the bank route is the authoritative one.
    BankAccount: DIRECT + ('bank__company',),
    BankTransaction: DIRECT,
    CostCenter: COST_CENTER,
    Project: PROJECT,
}


def company_lookups(model):
    lookups = COMPANY_LOOKUPS.get(model)
    if lookups is None:
        raise ImproperlyConfigured(
            f'{model._meta.label} has no company scope registered in '
            f'accounting.reports.base.domain.COMPANY_LOOKUPS. Add one '
            f'(and confirm it is not a lone nullable route) before reporting on it.')
    return lookups


def company_q(model, company, prefix=''):
    """The ``Q`` that scopes ``model`` to ``company``, optionally through a relation prefix."""
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    condition = Q()
    for lookup in company_lookups(model):
        condition |= Q(**{f'{prefix}{lookup}': company})
    return condition


def scope_to_company(queryset, company):
    """
    Scope a queryset to a company using the registered rule for its model.

    Every registered lookup is a forward many-to-one traversal, so the OR cannot fan a row out
    into duplicates and no ``distinct()`` is needed.
    """
    return queryset.filter(company_q(queryset.model, company))


# ── trap 1: which entry statuses count towards a balance ─────────────────────

#: Statuses that are *not* yet real accounting but that management reporting sometimes wants
#: to see. Including them makes every figure provisional; the report must say so.
UNPOSTED_STATUSES = ('DRAFT', 'SUBMITTED', 'RESUBMITTED')

PROVISIONAL_NOTE = (
    'PROVISIONAL — this run includes draft, submitted and resubmitted vouchers, which are not '
    'yet posted to the general ledger. The figures below will not agree with the statutory '
    'ledger and must not be used for statutory reporting.'
)


def balance_statuses(include_unposted=False):
    """
    The entry statuses a balance sums.

    Always ``BALANCE_STATUSES`` (POSTED + REVERSED, trap 1). ``include_unposted`` additionally
    pulls in the in-flight statuses for a management "what if everything posted" view — never
    the default, and always paired with :data:`PROVISIONAL_NOTE`.
    """
    if include_unposted:
        return tuple(BALANCE_STATUSES) + UNPOSTED_STATUSES
    return tuple(BALANCE_STATUSES)


# ── traps 2 & 3: account type and normal balance ─────────────────────────────

ASSET_TYPES = ('ASSET',)
LIABILITY_TYPES = ('LIABILITY', 'EQUITY & LIABILITIES')
EQUITY_TYPES = ('EQUITY',)
REVENUE_TYPES = ('REVENUE', 'INCOME')
EXPENSE_TYPES = ('EXPENSE', 'EXPENDITURE')

#: Everything that belongs on the Statement of Financial Position.
BALANCE_SHEET_TYPES = ASSET_TYPES + LIABILITY_TYPES + EQUITY_TYPES
#: Everything that belongs on the Statement of Profit or Loss.
PROFIT_LOSS_TYPES = REVENUE_TYPES + EXPENSE_TYPES

#: Types whose natural balance is a debit — i.e. ``debit - credit`` is the presentation sign.
DEBIT_NATURE_TYPES = ASSET_TYPES + EXPENSE_TYPES

# 'EQUITY & LIABILITIES' is a combined head used by charts that do not split the two; it is
# reported under Liabilities, and its own children carry the finer classification.
STATEMENT_SECTIONS = (
    ('ASSETS', ASSET_TYPES),
    ('LIABILITIES', LIABILITY_TYPES),
    ('EQUITY', EQUITY_TYPES),
    ('REVENUE', REVENUE_TYPES),
    ('EXPENSES', EXPENSE_TYPES),
)

SECTION_OF_TYPE = {
    account_type: section
    for section, types in STATEMENT_SECTIONS
    for account_type in types
}

SECTION_LABELS = {
    'ASSETS': 'Assets',
    'LIABILITIES': 'Liabilities',
    'EQUITY': 'Equity',
    'REVENUE': 'Revenue',
    'EXPENSES': 'Expenses',
}


def normal_balance_of(account):
    """
    'DEBIT' or 'CREDIT' for an account (trap 2).

    Derived from ``account_type`` because ``Account.normal_balance`` defaults to ``''`` and is
    blank on most real charts. The stored value is consulted only when the type is unrecognised,
    and 'DEBIT' is the final fallback so this never returns an empty string.
    """
    account_type = (getattr(account, 'account_type', '') or '').upper()
    if account_type in DEBIT_NATURE_TYPES:
        return 'DEBIT'
    if account_type in (LIABILITY_TYPES + EQUITY_TYPES + REVENUE_TYPES):
        return 'CREDIT'
    return (getattr(account, 'normal_balance', '') or 'DEBIT').upper()


def is_debit_nature(account_type):
    return (account_type or '').upper() in DEBIT_NATURE_TYPES


def presentation_amount(account_type, signed_balance):
    """
    A signed ``debit - credit`` balance as the positive figure a statement prints.

    A credit-nature account (liability, equity, revenue) carries a negative ``debit - credit``
    balance when it holds what it should, so it is flipped for presentation. A genuinely
    contrary balance therefore prints negative, which is the correct signal.
    """
    balance = signed_balance or ZERO
    return balance if is_debit_nature(account_type) else -balance


# ── trap 4: multi-COA scoping ────────────────────────────────────────────────

#: The four fields that identify which chart of accounts a row belongs to. Mother COA is all
#: blank, which is a real value — the filter is always applied, never skipped when empty.
COA_SCOPE_FIELDS = ('coa_entity_type', 'coa_entity_id', 'reference_id')

MOTHER_COA_LABEL = 'Mother COA'


def coa_scope_q(scope, prefix=''):
    """
    The ``Q`` pinning rows to one chart of accounts (trap 4).

    ``scope`` is the dict :meth:`AccountingReportContext.resolve_coa_scope` returns. Both
    ``Account`` and ``JournalEntry`` carry the same three fields, so the same ``Q`` works
    against either with an appropriate ``prefix`` (e.g. ``'entry'`` from ``JournalLine``).

    ``JournalEntry`` declares these fields ``null=True`` while ``Account`` does not, so a mother
    COA entry can hold either ``''`` or ``NULL``. Matching mother COA therefore has to accept
    both, or every system-generated voucher silently drops out of the ledger.
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    condition = Q()
    for field in COA_SCOPE_FIELDS:
        value = (scope or {}).get(field) or ''
        if value:
            condition &= Q(**{f'{prefix}{field}': value})
        else:
            condition &= (Q(**{f'{prefix}{field}': ''}) | Q(**{f'{prefix}{field}__isnull': True}))
    return condition


def coa_scope_label(scope):
    """Human-readable name of a COA scope, for the report's parameters block."""
    scope = scope or {}
    if not any(scope.get(field) for field in COA_SCOPE_FIELDS):
        return MOTHER_COA_LABEL
    name = scope.get('coa_entity_name') or scope.get('coa_entity_id') or ''
    entity_type = (scope.get('coa_entity_type') or '').replace('_', ' ').title()
    reference = scope.get('reference_id') or ''
    parts = [part for part in (entity_type, name) if part]
    label = ' — '.join(parts) or reference or MOTHER_COA_LABEL
    return f'{label} ({reference})' if reference and parts else label


# ── trap 5: no year-end close ────────────────────────────────────────────────

RETAINED_EARNINGS_NOTE = (
    'This company runs no year-end closing entry, so profit is never rolled into a retained '
    'earnings account in the ledger. Equity below is therefore completed by the report: '
    '"Retained earnings brought forward" is the net of every income and expenditure account '
    'from inception to the start of the period, and "Profit / (loss) for the period" is the '
    'same net within the period. Together they make the statement balance.'
)


def retained_earnings_split(pl_balance_to_period_start, pl_balance_to_as_of):
    """
    Equity's two derived lines (trap 5), from cumulative P&L balances.

    Both inputs are signed ``debit - credit`` sums over :data:`PROFIT_LOSS_TYPES` accounts —
    the first from inception to the day before the period starts, the second from inception to
    the as-of date. Returns ``(brought_forward, for_the_period)`` already flipped to the
    credit-positive convention equity prints in, so a profit is positive.
    """
    brought_forward = -(pl_balance_to_period_start or ZERO)
    cumulative = -(pl_balance_to_as_of or ZERO)
    return brought_forward, cumulative - brought_forward


# ── secondary facts worth naming ─────────────────────────────────────────────

#: ``JournalLine`` has no project FK. Project is reached only through the cost centre, which is
#: NOT NULL on every line, so no line is ever lost to a null cost centre.
LINE_PROJECT_PATH = 'cost_center__cost_center_project'

#: Amounts on ``JournalLine`` are base (company) currency only — there is no transaction-currency
#: amount on the line, and ``FxRate.date`` is ``auto_now_add`` so historical rates cannot be
#: back-dated. Reports present base currency and say so.
BASE_CURRENCY_NOTE = (
    'All amounts are stated in the company base currency. Journal lines carry no '
    'transaction-currency amount, so no revaluation or presentation-currency translation is '
    'applied.'
)


# ── self-check (called by the report-engine regression test) ────────────────

def validate_company_lookups():
    """
    Prove every registered lookup still resolves against the live model metadata, and that no
    route silently depends on a nullable FK unless the model has an alternative route. Returns a
    list of human-readable problems; the regression test compares this against a documented
    allow-list rather than requiring it to be empty (Project's and CostCenter's sole or partial
    nullable routes are known and accepted, exactly as in the procurement, requisition and
    inventory domain modules).
    """
    problems = []
    for model, lookups in COMPANY_LOOKUPS.items():
        if not lookups:
            problems.append(f'{model._meta.label}: no lookups declared')
            continue
        for lookup in lookups:
            nullable_hops = []
            current = model
            for part in lookup.split('__'):
                try:
                    field = current._meta.get_field(part)
                except FieldDoesNotExist:
                    problems.append(
                        f'{model._meta.label}: "{lookup}" breaks at "{part}" '
                        f'(no such field on {current._meta.label})')
                    break
                if getattr(field, 'null', False):
                    nullable_hops.append(part)
                related = getattr(field, 'related_model', None)
                if related is None:
                    break
                current = related
            else:
                if current.__name__ != 'CompanyModelSnapShot':
                    problems.append(
                        f'{model._meta.label}: "{lookup}" ends at '
                        f'{current._meta.label}, not CompanyModelSnapShot')
                elif nullable_hops and len(lookups) == 1:
                    problems.append(
                        f'{model._meta.label}: sole route "{lookup}" passes through '
                        f'nullable {nullable_hops} — rows will be dropped silently')
    return problems
