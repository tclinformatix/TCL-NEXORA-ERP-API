"""
The statements, asked for in words: position at a date, performance over a window.

## Why these are not more dashboard widgets

Every other provider on this tab answers for the window the dashboard's filter
bar is showing. These answer a question somebody typed -- "total assets last
fiscal year", "expenses on 3 March", "profit this year against last" -- so the
window is part of the question, and has to be resolved here rather than read
off a filter bar.

## The figures are the reports hub's figures

Nothing below adds up a statement. `position_totals` is the function the
Balance Sheet reads its own KPI cards from, and `movement_values` is the one the
Income Statement builds its rows from, so a number quoted from here is the
number on the page behind it -- including the two things a fresh implementation
gets wrong: the chart-of-accounts scope (mother chart unless one is named, the
hub's rule) and the equity this ledger never closes into an account.

## A fiscal year is looked up, never computed

`fy=current|previous|<end year>` resolves against the company's `FiscalYear`
rows. A company with no matching row gets `available: false` and a reason. It
does not get July to June, which is right for most companies here and silently
wrong for the rest.
"""
import datetime as dt
from functools import cached_property

from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum

from accounting.models import Account, FiscalYear
from accounting.reports.balance_sheet.utils import position_totals
from accounting.reports.base.domain import (
    ASSET_TYPES,
    BALANCE_SHEET_TYPES,
    EQUITY_TYPES,
    EXPENSE_TYPES,
    LIABILITY_TYPES,
    PROFIT_LOSS_TYPES,
    REVENUE_TYPES,
    coa_scope_label,
    coa_scope_q,
    normal_balance_of,
    presentation_amount,
)
from accounting.reports.base.gl import AccountTree, GLQuery
from accounting.reports.base.report_context import (
    COA_SCOPE_SEPARATOR,
    COMPARATIVE_CHOICES,
    MOTHER_COA_TOKEN,
    AccountingReportContext,
)
from accounting.reports.base.statement import section_root_ids, section_total
from accounting.reports.income_statement.utils import movement_values

from analytics.core import params as param_utils
from analytics.core import periods
from analytics.core.cache import (
    DOMAIN_CONFIG, DOMAIN_LEDGER, DOMAIN_PAYABLES, TTL_SERIES,
)
from analytics.core.context import AS_OF_EXPLICIT, LEDGER_PARAMS
from analytics.core.errors import BadParameter
from analytics.core.money import CENTS, ZERO, money, ratio, to_decimal
from analytics.core.provider import AIMetric, AIParam, register

from .base import FinanceProvider
from .receivables import UNTAGGED_KEY, split_by_party

#: How many accounts a ranked list carries. Shorter than the dashboard's
#: `TOP_N`: these rows are read out in a sentence, not scanned in a table.
TOP_ROWS = 5

FY_CURRENT = 'current'
FY_PREVIOUS = 'previous'

EQUITY_BASIS = (
    'Equity includes retained earnings brought forward and the profit for the '
    'period, because this ledger runs no year-end closing entry.'
)


class LedgerUnavailable(Exception):
    """The question is well formed but this company's setup cannot answer it."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _day(value):
    return f'{value.day} {value:%b %Y}'


class LedgerProvider(FinanceProvider):
    """What the statement-shaped providers share: chart scope, window, fiscal year."""

    cache_domains = (DOMAIN_LEDGER, DOMAIN_CONFIG)
    cache_ttl = TTL_SERIES

    # ------------------------------------------------------------------
    # parameters

    def param(self, name, choices=None):
        """One of `LEDGER_PARAMS`, trimmed; lower-cased and checked when `choices` is given."""
        value = param_utils.get_str(self.context.extra, name)
        if value is None or choices is None:
            return value
        lowered = value.lower()
        if lowered not in choices:
            raise BadParameter(f"'{name}' must be one of: {', '.join(sorted(choices))}.")
        return lowered

    def cache_extra(self):
        """
        Every ledger parameter, normalised -- including the ones this provider
        does not read. Two questions that differ in any of them are different
        questions, and listing all of them here is cheaper than finding out
        which provider forgot one.
        """
        extra = self.context.extra
        entry = {
            name: str(extra.get(name) or '').strip().casefold() for name in LEDGER_PARAMS
        }
        entry[AS_OF_EXPLICIT] = self.as_of_explicit
        return entry

    @property
    def as_of_explicit(self):
        return bool(self.context.extra.get(AS_OF_EXPLICIT))

    @property
    def today(self):
        """
        The day "to date" stops at. `context.as_of` IS today unless the caller
        sent one, and reading it from there keeps this in the cache key.
        """
        return dt.date.today() if self.as_of_explicit else self.context.as_of

    # ------------------------------------------------------------------
    # chart of accounts

    @cached_property
    def scope(self):
        """
        The one chart of accounts this answer is drawn from.

        Empty or `mother` is the mother chart. A `type|id|ref` token is the
        value the reports hub's own dropdown sends. Anything else is a name as
        somebody said it, matched against the charts this company runs -- and
        an unknown or ambiguous name is refused with the list, never guessed.
        """
        company = self.company_id
        raw = self.param('coa_entity')
        if not raw or raw.lower() == MOTHER_COA_TOKEN:
            return AccountingReportContext.resolve_coa_scope({}, company)

        if COA_SCOPE_SEPARATOR in raw:
            token = raw
        else:
            scopes = AccountingReportContext.available_coa_scopes(company)
            wanted = raw.casefold()
            matches = [entry for entry in scopes if entry['name'].casefold() == wanted]
            if not matches:
                matches = [entry for entry in scopes if wanted in entry['name'].casefold()]
            if len(matches) != 1:
                names = ', '.join(entry['name'] for entry in scopes)
                problem = 'matches more than one' if matches else 'is not a'
                raise BadParameter(
                    f"'{raw}' {problem} chart of accounts for this company. "
                    f"Available charts: {names}.")
            token = matches[0]['id']

        try:
            return AccountingReportContext.resolve_coa_scope({'coa_entity': token}, company)
        except ValidationError as exc:
            raise BadParameter('; '.join(exc.messages))

    def gl(self, company_id=None, account_types=None):
        """`FinanceProvider.gl`, pinned to the resolved chart rather than the mother one."""
        company_id = company_id or self.company_id
        return GLQuery(
            company=company_id,
            scope=self.scope,
            companies=[company_id],
            cost_center=self.context.cost_center_id or None,
            account_types=account_types,
            include_unposted=self.context.include_unposted,
        )

    # ------------------------------------------------------------------
    # fiscal years and the window

    @cached_property
    def fiscal_years(self):
        """Newest first."""
        return list(AccountingReportContext.company_fiscal_years(self.company_id))

    def current_fiscal_year(self, on_date=None):
        """The hub's rule: the active year, else the one covering the date, else the latest."""
        return AccountingReportContext.current_fiscal_year(
            self.company_id, on_date=on_date or self.today)

    def fiscal_year(self, selector):
        """The `FiscalYear` a `fy=` value names, or `LedgerUnavailable`."""
        selector = selector.lower()
        if not self.fiscal_years:
            raise LedgerUnavailable(
                'No fiscal year is set up for this company, so a fiscal-year '
                'figure cannot be worked out. Ask with explicit dates instead.')

        if selector == FY_CURRENT:
            return self.current_fiscal_year()

        if selector == FY_PREVIOUS:
            current = self.current_fiscal_year()
            earlier = [year for year in self.fiscal_years
                       if year.end_date < current.start_date]
            if earlier:
                return earlier[0]
            raise LedgerUnavailable(
                f'There is no fiscal year before {self.fy_label(current)} on '
                f'record for this company.')

        if not (selector.isdigit() and len(selector) == 4):
            raise BadParameter(
                "'fy' must be current, previous or the year a fiscal year ends in, "
                "such as 2026.")
        for year in self.fiscal_years:
            if year.end_date.year == int(selector):
                return year
        known = ', '.join(f'FY{year.end_date.year}' for year in self.fiscal_years)
        raise LedgerUnavailable(
            f'No fiscal year ending in {selector} is set up for this company. '
            f'Fiscal years on record: {known}.')

    @staticmethod
    def fy_label(year):
        """Named by the year it ENDS in, the way `FiscalYear.label_for` numbers documents."""
        return (f'FY{year.end_date.year} '
                f'({_day(year.start_date)} – {_day(year.end_date)})')

    def window(self):
        """
        `(date_from, date_to, fiscal_year or None)`, in the hub's order of
        precedence: a named fiscal year, then explicit dates, then the current
        fiscal year.

        A fiscal-year window that runs past today stops at today. "This year"
        asked in March means the year so far, and stopping there is also what
        makes a prior-year comparison like for like rather than three months
        against twelve.
        """
        selector = self.param('fy')
        if selector:
            year = self.fiscal_year(selector)
            return (*self._to_date(year.start_date, year.end_date), year)

        date_from, date_to = self.context.date_from, self.context.date_to
        if date_from and date_to:
            return date_from, date_to, self._year_spanning(date_from, date_to)

        current = self.current_fiscal_year(on_date=date_to or date_from)
        if not (date_from or date_to):
            if current is None:
                raise LedgerUnavailable(
                    'No fiscal year is set up for this company, so "this year" '
                    'has no dates. Ask with explicit dates instead.')
            return (*self._to_date(current.start_date, current.end_date), current)

        # Half-open, resolved exactly as `AccountingReportContext.date_range` does.
        date_to = date_to or (current.end_date if current else self.today)
        if not date_from:
            date_from = (current.start_date if current
                         else date_to - dt.timedelta(days=365))
        if date_from > date_to:
            raise BadParameter("'date_from' cannot be after 'date_to'.")
        return date_from, date_to, None

    def _to_date(self, start, end):
        if start <= self.today < end:
            return start, self.today
        return start, end

    def _year_spanning(self, date_from, date_to):
        for year in self.fiscal_years:
            if year.start_date == date_from and year.end_date == date_to:
                return year
        return None

    def period(self):
        """
        `(period_start, as_of, fiscal_year or None)`.

        `period_start` only decides how completed equity SPLITS between
        brought forward and profit for the period; the total does not depend on
        it. So a date with no fiscal year around it still gets an answer, with
        the whole unclosed result shown as one figure, where a missing year
        that was asked for by name does not.
        """
        named = self.param('fy')
        windowed = bool(named or self.context.date_from or self.context.date_to)
        if self.as_of_explicit and not windowed:
            return self._period_around(self.context.as_of)

        try:
            start, end, year = self.window()
        except LedgerUnavailable:
            if named:
                raise
            return None, self.context.as_of, None

        as_of = self.context.as_of if self.as_of_explicit else min(end, self.today)
        if as_of < start:
            return self._period_around(as_of)
        return start, as_of, year

    def _period_around(self, as_of):
        year = FiscalYear.find_year_for_date(company=self.company_id, on_date=as_of)
        return (year.start_date if year else None), as_of, year

    def ledger_basis(self):
        return f'{self.basis} Chart of accounts: {coa_scope_label(self.scope)}.'

    def refused(self, reason, **payload):
        return self.unavailable(reason, chart=coa_scope_label(self.scope), **payload)


def _ranked(tree, own, account_types, whole):
    """
    The largest accounts of one section by their OWN figure, with their share.

    Own, not rolled: a header's rolled figure is its children's, and ranking
    both would list "Current assets" above the bank account that is most of it.
    `share` is `None` for every row when any account in the section is on the
    wrong side for its type.
    """
    wanted = set(account_types)
    ranked = []
    for account in tree.ordered():
        if account.account_type not in wanted:
            continue
        value = own(account.id)
        if value == ZERO:
            continue
        ranked.append((value, account))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].code or '', pair[1].name))

    # A share is only stated of a total every account adds TO. Once one is on
    # the wrong side the total is a net figure, and shares of it stop adding
    # up: on a real ledger the two largest assets were "96%" and "77%" of
    # total assets, because a third of the section was in credit.
    netted = any(value < ZERO for value, _ in ranked)
    return [
        {
            'code': account.code,
            'name': account.name,
            'value': money(value),
            'share': None if netted else ratio(value, whole),
        }
        for value, account in ranked[:TOP_ROWS]
    ]


@register
class PositionProvider(LedgerProvider):
    """`finance.position` -- assets, liabilities and completed equity at a date."""

    key = 'finance.position'

    ai_summary = (
        'Total assets, liabilities and equity as at a date -- the Balance '
        'Sheet\'s own totals, with equity completed by retained earnings and '
        'the profit for the period, whether it balances, and the largest '
        'accounts on each side.'
    )
    ai_params = (
        AIParam('as_of', type='date'),
        AIParam('fy'),
        AIParam('coa_entity'),
    )
    ai_metrics = (
        AIMetric('assets', unit='amount'),
        AIMetric('liabilities', unit='amount'),
        AIMetric('equity_total', unit='amount'),
        AIMetric('retained_brought_forward', unit='amount'),
        AIMetric('profit_for_period', unit='amount'),
        AIMetric('difference', unit='amount'),
        AIMetric('liabilities_to_assets', unit='percent'),
        AIMetric('balances', unit='boolean'),
        AIMetric('negative_equity', unit='boolean'),
    )

    def build(self):
        refusal = self.guard(available=False)
        if refusal is not None:
            return refusal

        try:
            period_start, as_of, year = self.period()
        except LedgerUnavailable as exc:
            return self.refused(exc.reason)

        company, scope = self.company_id, self.scope
        tree = AccountTree(company, scope, account_types=BALANCE_SHEET_TYPES)
        gl = self.gl()
        totals = position_totals(
            tree, gl, AccountingReportContext, company, scope, period_start, as_of)

        balances = gl.balances_as_of(as_of)

        def own(account_id):
            return presentation_amount(
                tree.by_id[account_id].account_type, balances.get(account_id))

        difference = totals['difference']
        return self.ok(
            available=True,
            as_of=as_of.isoformat(),
            period_start=period_start.isoformat() if period_start else None,
            fiscal_year=self.fy_label(year) if year else None,
            chart=coa_scope_label(scope),
            assets=money(totals['assets']),
            liabilities=money(totals['liabilities']),
            equity_posted=money(totals['equity_posted']),
            retained_brought_forward=money(totals['retained_brought_forward']),
            profit_for_period=money(totals['profit_for_period']),
            equity_total=money(totals['equity']),
            # Zero on a sound ledger. Reported, never absorbed: a statement that
            # does not balance is the finding.
            difference=money(difference),
            balances=abs(difference) < CENTS,
            liabilities_to_assets=ratio(totals['liabilities'], totals['assets']),
            negative_equity=totals['equity'] < ZERO,
            top_assets=_ranked(tree, own, ASSET_TYPES, totals['assets']),
            top_liabilities=_ranked(tree, own, LIABILITY_TYPES, totals['liabilities']),
            # Posted equity accounts only. The two derived lines have no
            # account and are stated above.
            top_equity=_ranked(tree, own, EQUITY_TYPES, totals['equity']),
            basis=f'{self.ledger_basis()} {EQUITY_BASIS}',
        )


@register
class PerformanceProvider(LedgerProvider):
    """`finance.performance` -- income, expenses and profit over a window."""

    key = 'finance.performance'

    ai_summary = (
        'Income, expenses, profit and margin for a fiscal year, a date range '
        'or a single day -- the Income Statement\'s own totals -- with the '
        'largest income and expense accounts and, when asked, the change '
        'against the prior period or the same period last year.'
    )
    ai_params = (
        AIParam('fy'),
        AIParam('comparative', choices=('prior_period', 'prior_year')),
        AIParam('coa_entity'),
    )
    ai_metrics = (
        AIMetric('income', unit='amount'),
        AIMetric('expenses', unit='amount'),
        AIMetric('profit', unit='amount'),
        AIMetric('margin', unit='percent'),
        AIMetric('loss', unit='boolean'),
    )

    def build(self):
        refusal = self.guard(available=False)
        if refusal is not None:
            return refusal

        try:
            date_from, date_to, year = self.window()
        except LedgerUnavailable as exc:
            return self.refused(exc.reason)
        mode = self.param('comparative', choices=COMPARATIVE_CHOICES)

        tree = AccountTree(self.company_id, self.scope, account_types=PROFIT_LOSS_TYPES)
        gl = self.gl(account_types=PROFIT_LOSS_TYPES)
        current = self._figures(tree, gl, date_from, date_to)

        payload = dict(
            available=True,
            window=self.window_block(date_from, date_to),
            fiscal_year=self.fy_label(year) if year else None,
            to_date=bool(year and date_to < year.end_date),
            chart=coa_scope_label(self.scope),
            **self._totals(current),
            top_revenue=_ranked(tree, current['own'], REVENUE_TYPES, current['income']),
            top_expenses=_ranked(tree, current['own'], EXPENSE_TYPES, current['expenses']),
            basis=(f'{self.ledger_basis()} Each figure is the movement within the '
                   f'window, not a cumulative balance.'),
        )

        if mode and mode != 'none':
            prior_from, prior_to = AccountingReportContext.comparative_range(
                {'comparative': mode}, date_from, date_to)
            prior = self._figures(tree, gl, prior_from, prior_to)
            payload['comparison'] = {
                'mode': mode,
                **self.window_block(prior_from, prior_to),
                **self._totals(prior),
            }
            payload['change'] = {
                key: _change(current[key], prior[key])
                for key in ('income', 'expenses', 'profit')
            }
            payload['top_changes'] = self._top_changes(tree, current['own'], prior['own'])

        return self.ok(**payload)

    @staticmethod
    def _figures(tree, gl, date_from, date_to):
        rolled, own = movement_values(tree, gl, date_from, date_to)

        def total(account_types):
            return section_total(
                tree, section_root_ids(tree, account_types), rolled, 'movement')

        income, expenses = total(REVENUE_TYPES), total(EXPENSE_TYPES)
        return {
            'income': income,
            'expenses': expenses,
            'profit': income - expenses,
            'own': lambda account_id: own(account_id)['movement'],
        }

    @staticmethod
    def _totals(figures):
        return {
            'income': money(figures['income']),
            'expenses': money(figures['expenses']),
            'profit': money(figures['profit']),
            # `None`, not zero, on no income: see `money.ratio`.
            'margin': ratio(figures['profit'], figures['income']),
            'loss': figures['profit'] < ZERO,
        }

    @staticmethod
    def _top_changes(tree, current, prior):
        """The accounts that moved most between the two windows, either way."""
        revenue = set(REVENUE_TYPES)
        moved = []
        for account in tree.ordered():
            now, before = current(account.id), prior(account.id)
            if now == before:
                continue
            moved.append((now - before, now, before, account))
        moved.sort(key=lambda entry: (-abs(entry[0]), entry[3].code or '', entry[3].name))
        return [
            {
                'code': account.code,
                'name': account.name,
                'section': 'income' if account.account_type in revenue else 'expenses',
                'value': money(now),
                'prior': money(before),
                'change': money(change),
            }
            for change, now, before, account in moved[:TOP_ROWS]
        ]


def _change(current, prior):
    """
    The movement between two figures, and its size against the earlier one.

    `pct` is `None` when the earlier figure is zero -- growth from nothing has
    no percentage -- and is taken against its magnitude, so a loss that narrows
    reads as an improvement rather than as a negative of a negative.
    """
    amount = current - prior
    return {
        'amount': money(amount),
        'pct': float(amount / abs(prior) * 100) if prior else None,
        'direction': 'up' if amount > ZERO else 'down' if amount < ZERO else 'flat',
    }


# ══════════════════════════════════════════════════════════════════════════
# parties

PARTY_SUPPLIER = 'SUPPLIER'
PARTY_CUSTOMER = 'CUSTOMER'

#: The kinds of party this answers for, and the word for each in a sentence.
PARTY_NOUNS = {
    PARTY_SUPPLIER: 'supplier',
    PARTY_CUSTOMER: 'customer',
    'EMPLOYEE': 'employee',
    'PROJECT': 'project',
}

#: A ranked list a person will read, not page through. `party_count` says how
#: many there are; the vendor statement is where the rest live.
PARTY_ROWS = 50

#: How many names an "which one did you mean" answer offers.
CANDIDATES = 8


@register
class PartyBalancesProvider(LedgerProvider):
    """
    `finance.party_balances` -- who the company owes, or is owed by, per the ledger.

    ## The ledger, not the bills

    `finance.ap_ageing` and `procurement.payables` add up open vendor bills.
    This reads the control account those bills post to and splits it by the
    party tagged on each line, so its total IS the balance sheet's payables
    figure -- including whatever reached that account by journal, with no bill
    behind it. The two answer different questions and `basis` says which this
    is.

    ## Which account is "payables"

    `ProcurementAccountingConfig.grni_ap_account`, despite the name: it is the
    real AP that a vendor bill credits. `default_ap_account` is the GR-IR
    clearing account a goods receipt credits before any invoice exists -- a
    liability, but not yet a debt to anyone with a bill. It is reported
    separately under `include_grir` and never added to the headline.

    ## A balance on the wrong side is not a small liability

    A supplier in debit on the payables account is an advance or an
    overpayment. Ranking it among the liabilities would put a negative row at
    the bottom of "who do we owe most"; it is listed apart as `contrary_rows`.
    """

    key = 'finance.party_balances'
    cache_domains = (DOMAIN_LEDGER, DOMAIN_CONFIG, DOMAIN_PAYABLES)

    ai_summary = (
        'Balances per supplier, customer, employee or project from the ledger '
        '-- the payables (or receivables) control account split by the party '
        'tagged on each line, ranked largest first, with the untagged '
        'remainder so it ties to the balance sheet. For overdue or aged bills '
        'use finance.ap_ageing instead.'
    )
    ai_params = (
        AIParam('entity_type', choices=tuple(PARTY_NOUNS)),
        AIParam('party'),
        AIParam('as_of', type='date'),
        AIParam('fy'),
        AIParam('include_grir', type='boolean'),
        AIParam('coa_entity'),
    )
    ai_metrics = (
        AIMetric('total', unit='amount'),
        AIMetric('party_count', unit='count'),
        AIMetric('concentration_top3_share', unit='percent'),
        AIMetric('untagged_amount', unit='amount'),
        AIMetric('untagged_share', unit='percent'),
        AIMetric('contrary_total', unit='amount'),
        AIMetric('excluded_bill_count', unit='count'),
    )
    ai_list_field = 'rows'

    def build(self):
        empties = {'rows': [], 'total': None}
        refusal = self.guard(available=False, **empties)
        if refusal is not None:
            return refusal

        entity_type = (self.param('entity_type') or PARTY_SUPPLIER).upper()
        if entity_type not in PARTY_NOUNS:
            raise BadParameter(
                f"'entity_type' must be one of: {', '.join(sorted(PARTY_NOUNS))}.")
        noun = PARTY_NOUNS[entity_type]
        include_grir = param_utils.get_bool(self.context.extra, 'include_grir')
        # As at today unless a date was sent -- or a fiscal year was named,
        # which means as at its last day (today, for the one still running).
        as_of = self.context.as_of
        if self.param('fy') and not self.as_of_explicit:
            try:
                _, as_of, _ = self.period()
            except LedgerUnavailable as exc:
                return self.refused(exc.reason, **empties)

        party = None
        wanted = self.param('party')
        if wanted:
            matches = self._match_party(wanted, entity_type)
            if not matches:
                return self.refused(
                    f'No {noun} matching "{wanted}" is registered as a ledger '
                    f'party for this company.', not_found=True, **empties)
            if len(matches) > 1:
                return self.refused(
                    f'More than one {noun} matches "{wanted}".',
                    ambiguous=True,
                    candidates=[{'code': entry.code or None, 'name': entry.display_name}
                                for entry in matches[:CANDIDATES]],
                    **empties)
            party = matches[0]

        tree = AccountTree(self.company_id, self.scope)
        gl = self.gl()
        payload = {}

        if entity_type in (PARTY_SUPPLIER, PARTY_CUSTOMER):
            roots, missing = self._control_roots(entity_type, tree)
            if not roots:
                return self.refused(missing, **empties)
            account_ids = self._subtree(tree, roots)
            rows, total = split_by_party(gl, account_ids, as_of)
            control = ', '.join(
                f'{tree.by_id[root].code} {tree.by_id[root].name}' for root in roots)
            payload.update(
                basis_kind='control_account',
                control_accounts=[{'code': tree.by_id[root].code,
                                   'name': tree.by_id[root].name} for root in roots],
                account_count=len(account_ids),
            )
            side = 'payables' if entity_type == PARTY_SUPPLIER else 'receivables'
            basis = (f'Ledger basis: the {side} control account ({control}) split '
                     f'by the party tagged on each line, as at {_day(as_of)}. Not '
                     f'the bill-based ageing.')
        else:
            rows, total = split_by_party(
                self.gl(account_types=BALANCE_SHEET_TYPES), None, as_of,
                entity_type=entity_type, credit_positive=True)
            account_ids = None
            payload.update(basis_kind='tagged_lines', control_accounts=[], account_count=None)
            basis = (f'Ledger basis: every balance-sheet line tagged to a {noun}, '
                     f'netted per {noun} as what the company owes them, as at '
                     f'{_day(as_of)}. No single control account holds these, so '
                     f'there is no untagged remainder to tie to.')

        untagged = next((row for row in rows if row['untagged']), None)
        parties = [row for row in rows if not row['untagged']]
        ranked = [row for row in parties if to_decimal(row['value']) > ZERO]
        contrary = sorted(
            (row for row in parties if to_decimal(row['value']) < ZERO),
            key=lambda row: (to_decimal(row['value']), row['label']))

        payload.update(
            available=True,
            as_of=as_of.isoformat(),
            entity_type=entity_type,
            # Which way a positive figure points. A customer's is owed TO the
            # company; everybody else's is owed BY it.
            meaning='owed_by_party' if entity_type == PARTY_CUSTOMER else 'owed_to_party',
            chart=coa_scope_label(self.scope),
            total=money(total),
            party_count=len(parties),
            rows=ranked[:PARTY_ROWS],
            top=ranked[0] if ranked else None,
            concentration_top3_share=ratio(
                sum((to_decimal(row['value']) for row in ranked[:3]), ZERO), total),
            contrary_rows=contrary[:CANDIDATES],
            contrary_count=len(contrary),
            contrary_total=money(sum((to_decimal(row['value']) for row in contrary), ZERO)),
            untagged_amount=money(untagged['value']) if untagged else money(ZERO),
            untagged_share=untagged['share'] if untagged else None,
            basis=f'{basis} {self.ledger_basis()}',
        )

        if entity_type == PARTY_SUPPLIER:
            payload.update(self._bills_posted_elsewhere(account_ids))
            if include_grir:
                payload.update(self._grir(tree, gl, account_ids, as_of, ranked + contrary))

        if party is not None:
            key = str(party.id)
            row = next((entry for entry in parties if entry['key'] == key), None)
            payload.update(
                party={'key': key, 'code': party.code or None, 'name': party.display_name},
                party_balance=row['value'] if row else money(ZERO),
                party_share=row['share'] if row else None,
                party_rank=ranked.index(row) + 1 if row in ranked else None,
                rows=[row] if row else [],
            )

        return self.ok(**payload)

    # ------------------------------------------------------------------

    def _match_party(self, wanted, entity_type):
        """
        The registered parties a name could mean: an exact code, else an exact
        name, else anything containing it. The first rule that finds something
        wins, so "ACME" names the supplier coded ACME even when three others
        have it in their names.
        """
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity

        registered = SubsidiaryEntity.objects.filter(
            company_id=self.company_id, entity_type=entity_type)
        for condition in (
            Q(code__iexact=wanted),
            Q(display_name__iexact=wanted),
            Q(display_name__icontains=wanted) | Q(code__icontains=wanted),
        ):
            found = list(registered.filter(condition)
                         .order_by('display_name', 'code')[:CANDIDATES + 1])
            if found:
                return found
        return []

    def _control_roots(self, entity_type, tree):
        """`(account ids in this chart, why there are none)`."""
        if entity_type == PARTY_SUPPLIER:
            from procurement.purchase_payable.models import ProcurementAccountingConfig

            configured = list(ProcurementAccountingConfig.objects.filter(
                company_id=self.company_id, grni_ap_account__isnull=False,
            ).values_list('grni_ap_account_id', flat=True))
            setting = 'ProcurementAccountingConfig.grni_ap_account'
            what = 'accounts payable'
        else:
            from accounting.bank_management.models import TreasuryAccountingConfig

            configured = list(TreasuryAccountingConfig.objects.filter(
                company_id=self.company_id, default_ar_control__isnull=False,
            ).values_list('default_ar_control_id', flat=True))
            setting = 'TreasuryAccountingConfig.default_ar_control'
            what = 'accounts receivable'

        if not configured:
            return [], (
                f'No {what} control account is configured for this company, so '
                f'the ledger has no account to read these balances from. Set '
                f'{setting} to enable this.')

        roots = self._in_this_chart(configured, tree)
        if not roots:
            return [], (
                f'The {what} control account is not part of the '
                f'{coa_scope_label(self.scope)} chart of accounts.')
        return roots, None

    def _in_this_chart(self, account_ids, tree):
        """
        Configured accounts as they exist in the chart being read.

        The configuration names ONE account, on the mother chart. An entity
        chart carries its own copy, linked back through `mother_account`, and
        that copy is the one its vouchers post to.
        """
        found = [account_id for account_id in account_ids if account_id in tree.by_id]
        elsewhere = [account_id for account_id in account_ids
                     if account_id not in tree.by_id]
        if elsewhere:
            found += [
                account_id for account_id in Account.objects.filter(
                    company_id=self.company_id, mother_account_id__in=elsewhere,
                ).filter(coa_scope_q(self.scope)).values_list('id', flat=True)
                if account_id in tree.by_id
            ]
        return found

    @staticmethod
    def _subtree(tree, roots):
        """The roots and everything beneath them -- postings land on the children."""
        found = set()
        for root in roots:
            found |= tree.descendants_of(root)
        return found

    def _bills_posted_elsewhere(self, account_ids):
        """
        Vendor bills whose payable was credited OUTSIDE the control subtree.

        Each bill snapshots the AP account it posted to. One that names an
        account this split does not read is a liability the ranking above
        cannot see, and saying so beats a "largest supplier" that is only the
        largest on one of two payables accounts.
        """
        from procurement.vendor_bill.models import VendorBill

        outside = list(
            VendorBill.objects.filter(
                company_id=self.company_id, ap_account__isnull=False)
            .filter(coa_scope_q(self.scope, prefix='ap_account'))
            .exclude(ap_account_id__in=list(account_ids))
            .values('ap_account__code', 'ap_account__name')
            .annotate(bills=Count('id'))
            .order_by('-bills', 'ap_account__code')
        )
        return {
            'excluded_ap_accounts': [
                {'code': row['ap_account__code'], 'name': row['ap_account__name'],
                 'bill_count': row['bills']}
                for row in outside[:CANDIDATES]
            ],
            'excluded_bill_count': sum(row['bills'] for row in outside),
        }

    def _grir(self, tree, gl, ap_account_ids, as_of, shown_rows):
        """Goods received and not yet invoiced, per party, beside the payable."""
        from procurement.purchase_payable.models import ProcurementAccountingConfig

        configured = list(ProcurementAccountingConfig.objects.filter(
            company_id=self.company_id, default_ap_account__isnull=False,
        ).values_list('default_ap_account_id', flat=True))
        account_ids = self._subtree(tree, self._in_this_chart(configured, tree))
        # One account doing both jobs has no separate accrual to show, and
        # reporting it would state the payable twice.
        account_ids -= set(ap_account_ids)
        if not account_ids:
            return {
                'grir_available': False,
                'grir_reason': (
                    'No separate goods-received-not-invoiced clearing account is '
                    'configured (ProcurementAccountingConfig.default_ap_account).'),
            }

        rows, total = split_by_party(gl, account_ids, as_of)
        by_party = {row['key']: row for row in rows}
        shown = set()
        for row in shown_rows:
            row['grir'] = by_party[row['key']]['value'] if row['key'] in by_party else money(ZERO)
            shown.add(row['key'])
        untagged = by_party.get(UNTAGGED_KEY)
        return {
            'grir_available': True,
            'grir_total': money(total),
            'grir_untagged': untagged['value'] if untagged else money(ZERO),
            # Received from, never yet billed by: no payable row to sit beside.
            'grir_only_rows': [
                {'key': row['key'], 'label': row['label'], 'code': row['code'],
                 'grir': row['value']}
                for row in rows
                if row['key'] not in shown and not row['untagged']
            ][:CANDIDATES],
        }


# ══════════════════════════════════════════════════════════════════════════
# one account


def _match_accounts(tree, wanted):
    """
    `(accounts, how)` for an account as somebody named it.

    An exact code, else an exact name, else a code prefix, else a name
    fragment -- the first rule that finds anything wins. Several hits are
    returned as several: the caller asks, it does not pick.

    One exception, and it is not a pick. When every hit sits under one of the
    hits, that one is the answer: "payables" matching `Payables` and the
    `Trade payables` beneath it means the head, whose balance already is the
    sum of the rest.
    """
    needle = wanted.strip().casefold()
    accounts = tree.ordered()
    rules = (
        ('code', lambda account: (account.code or '').casefold() == needle),
        ('name', lambda account: (account.name or '').casefold() == needle),
        ('code_prefix', lambda account: (account.code or '').casefold().startswith(needle)),
        ('name_contains', lambda account: needle in (account.name or '').casefold()),
    )
    for how, rule in rules:
        found = [account for account in accounts if rule(account)]
        if not found:
            continue
        if len(found) > 1:
            ids = {account.id for account in found}
            for account in found:
                if ids <= tree.descendants_of(account.id):
                    return [account], how
        return found, how
    return [], None


@register
class AccountBalanceProvider(LedgerProvider):
    """`finance.account_balance` -- one account or ledger head: opening, movement, closing."""

    key = 'finance.account_balance'

    ai_summary = (
        'The balance of one account or ledger head, named by code or by part '
        'of its name: opening, debits, credits and closing for a fiscal year, '
        'a date range or as at a date, rolled up over the accounts beneath '
        'it, with the largest of those listed.'
    )
    ai_params = (
        AIParam('account', required=True),
        AIParam('as_of', type='date'),
        AIParam('fy'),
        AIParam('coa_entity'),
    )
    ai_metrics = (
        AIMetric('opening', unit='amount'),
        AIMetric('debit', unit='amount'),
        AIMetric('credit', unit='amount'),
        AIMetric('movement', unit='amount'),
        AIMetric('closing', unit='amount'),
        AIMetric('contrary', unit='boolean'),
        AIMetric('child_count', unit='count'),
    )

    def build(self):
        refusal = self.guard(available=False)
        if refusal is not None:
            return refusal

        wanted = self.param('account')
        if not wanted:
            raise BadParameter(
                "'account' is required: an account code, or part of its name.")

        chart = coa_scope_label(self.scope)
        tree = AccountTree(self.company_id, self.scope)
        matches, matched_by = _match_accounts(tree, wanted)
        if not matches:
            return self.refused(
                f'No account matching "{wanted}" exists in the {chart} chart of '
                f'accounts.', not_found=True)
        if len(matches) > 1:
            return self.refused(
                f'More than one account matches "{wanted}".',
                ambiguous=True,
                candidate_count=len(matches),
                candidates=[self._describe(tree, account)
                            for account in matches[:CANDIDATES]])
        account = matches[0]

        try:
            start, end, year = self.period()
        except LedgerUnavailable as exc:
            return self.refused(exc.reason)

        opening, debit, credit = self._rolled(tree, account, start, end)

        def figures(account_id):
            account_type = tree.by_id[account_id].account_type
            before = opening[account_id]
            return (
                presentation_amount(account_type, before),
                presentation_amount(
                    account_type, before + debit[account_id] - credit[account_id]),
            )

        opened, closed = figures(account.id)
        children = []
        for child_id in tree.children_of.get(account.id, []):
            child_opened, child_closed = figures(child_id)
            if not (child_opened or child_closed or debit[child_id] or credit[child_id]):
                continue
            children.append((child_closed, tree.by_id[child_id]))
        children.sort(key=lambda pair: (-abs(pair[0]), pair[1].code or '', pair[1].name))

        return self.ok(
            available=True,
            account=self._describe(tree, account),
            matched_by=matched_by,
            # An income or expense account's cumulative balance runs from the
            # day the ledger opened, because nothing closes a year. For those
            # the figure to quote is `movement`, and this says which it is.
            statement=('profit_loss' if account.account_type in PROFIT_LOSS_TYPES
                       else 'balance_sheet'),
            window={
                'from': start.isoformat() if start else None,
                'to': end.isoformat(),
                'label': (periods.range_description(start, end) if start
                          else f'up to {_day(end)}'),
            },
            as_of=end.isoformat(),
            fiscal_year=self.fy_label(year) if year else None,
            chart=chart,
            opening=money(opened),
            debit=money(debit[account.id]),
            credit=money(credit[account.id]),
            movement=money(closed - opened),
            closing=money(closed),
            normal_side=normal_balance_of(account),
            # On the wrong side for its type: an overdrawn bank account, a
            # supplier account in debit.
            contrary=closed < ZERO,
            children=[
                {
                    'code': child.code,
                    'name': child.name,
                    'closing': money(value),
                    'share': ratio(value, closed),
                    'is_header': child.is_header,
                }
                for value, child in children[:CANDIDATES]
            ],
            child_count=len(children),
            basis=(f'{self.ledger_basis()} Opening is everything before '
                   f'{_day(start) if start else "the first posting"}; closing '
                   f'includes {_day(end)}.'),
        )

    @staticmethod
    def _describe(tree, account):
        return {
            'code': account.code,
            'name': account.name,
            'account_type': account.account_type,
            'is_header': account.is_header,
            'path': tree.path_of(account.id),
        }

    def _rolled(self, tree, account, start, end):
        """
        `(opening, debit, credit)`, each `{account_id: Decimal}` rolled up the tree.

        Read for the account's subtree only, through ONE `account_id__in` list.
        Not a chain of `Q(account=...) | Q(account=...)`: that shape, over a
        chart this size, is what ran the production database out of memory.
        """
        lines = self.gl().base_lines().filter(
            account_id__in=list(tree.descendants_of(account.id)))

        def grouped(queryset):
            return {
                row['account_id']: (to_decimal(row['debit']), to_decimal(row['credit']))
                for row in queryset.values('account_id').annotate(
                    debit=Sum('debit'), credit=Sum('credit'))
            }

        before = grouped(lines.filter(entry__date__lt=start)) if start else {}
        during = lines.filter(entry__date__lte=end)
        if start:
            during = during.filter(entry__date__gte=start)
        during = grouped(during)

        return (
            tree.rollup({key: debit - credit for key, (debit, credit) in before.items()}),
            tree.rollup({key: debit for key, (debit, _) in during.items()}),
            tree.rollup({key: credit for key, (_, credit) in during.items()}),
        )
