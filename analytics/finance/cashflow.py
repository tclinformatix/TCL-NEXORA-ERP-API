"""
Cash flow: where the money came from and where it went.

Two widgets, one algorithm. `finance.cashflow` answers "over this period, how
much did operating, investing and financing each provide or consume"; and
`finance.cashflow_series` answers the same question per bucket so it can be
drawn as a trend.

## The algorithm is the statement's, deliberately

`accounting/reports/cash_flow_statement/utils.py` already implements the
indirect method, and this reproduces its arithmetic step for step rather than
approximating it, so the tile and the PDF cannot disagree. In particular:

* classification comes from `reports.base.cashflow.classify`, which derives
  OPERATING/INVESTING/FINANCING/CASH from the account mappings the system
  already maintains -- bank tags, asset GL configs, loan liabilities, equity --
  and never from account NAMES, which are free text and would make the
  statement quietly wrong the first time someone renamed a head;
* the cash effect of a movement is always `-Δ`, whatever the account's nature.
  `cash_effect` owns that rule, and it is what makes the sections reconcile;
* accumulated depreciation stays OPERATING, because its movement IS the
  depreciation add-back the indirect method opens with.

## Why the variance is reported rather than hidden

Double entry makes `Σ Δ = 0` across every account, so the three sections must
sum to the movement on the cash accounts. The payload carries `variance` and
`reconciles` anyway. A non-zero variance is not a ledger error -- it is a
defect in this module or in the classification, and a dashboard that rounded it
away would hide the one number that proves the rest are trustworthy.
"""
from datetime import timedelta

from accounting.reports.base.cashflow import (
    ACTIVITY_LABELS, CASH, FINANCING, INVESTING, OPERATING, cash_effect, classify,
)
from accounting.reports.base.gl import AccountTree

from analytics.core import periods
from analytics.core.cache import (
    DOMAIN_CASH, DOMAIN_CONFIG, DOMAIN_LEDGER, TTL_HISTORICAL,
)
from analytics.core.errors import BadParameter
from analytics.core.money import ZERO, money, to_decimal
from analytics.core.provider import AIMetric, register

from .base import TOP_N, FinanceProvider

#: The order the statement prints them, which is the order an accountant reads.
SECTIONS = (OPERATING, INVESTING, FINANCING)

#: Ceiling on the series length, because each bucket costs its own grouped
#: query over the ledger. Sixty is the same cap HRM's series providers use, and
#: for the same reason: beyond it a chart is unreadable anyway, so the honest
#: answer is "choose a coarser granularity" rather than four hundred round
#: trips. A daily view of a year would otherwise be 365 aggregations.
MAX_BUCKETS = 60

CLASSIFICATION_NOTE = (
    'Activities are derived from the accounts the system already maps -- bank '
    'accounts, fixed-asset and loan configuration, equity -- never from account '
    'names. An account nothing classifies falls to operating, which is the right '
    'default: revenue, expenditure and working capital are the bulk of any chart.'
)

RECONCILES_NOTE = (
    'The three sections sum exactly to the movement on the cash accounts. '
    'Double entry guarantees this, so a difference would indicate a defect in '
    'how accounts were classified, not an error in the ledger.'
)


class CashflowBase(FinanceProvider):
    """Shared classification and per-window arithmetic."""

    cache_domains = (DOMAIN_LEDGER, DOMAIN_CASH, DOMAIN_CONFIG)
    cache_ttl = TTL_HISTORICAL

    def _tree_and_activities(self):
        """
        The whole chart in one query, and every account's activity.

        `AccountTree` loads the chart once and rolls up in memory; `classify`
        is a handful of id lookups over the mapping tables. Both are done once
        per request and reused across every bucket of the series, which is what
        keeps a twelve-bucket trend from being twelve classifications.
        """
        tree = AccountTree(self.company_id, {})
        activities = classify(self.company_id, tree.by_id.keys())
        return tree, activities

    def _totals_for(self, gl, tree, activities, date_from, date_to, want_rows=False):
        """
        `(section_totals, cash_movement, rows_by_activity)` for one window.

        Mirrors `CashFlowStatementReport._body` exactly -- see the module
        docstring. `want_rows` is off for the series, where only the three
        subtotals are drawn and building eight hundred account rows per bucket
        would be pure waste.
        """
        movements = gl.period_movements(date_from, date_to)
        totals = {OPERATING: ZERO, INVESTING: ZERO, FINANCING: ZERO}
        cash_movement = ZERO
        rows = {OPERATING: [], INVESTING: [], FINANCING: []}

        for account_id, account in tree.by_id.items():
            debit, credit = movements.get(account_id, (ZERO, ZERO))
            signed = to_decimal(debit) - to_decimal(credit)
            if not signed:
                continue

            activity = activities.get(account_id, OPERATING)
            if activity == CASH:
                # Cash itself is the thing being explained, not one of the
                # explanations. Its movement is what the sections reconcile TO.
                cash_movement += signed
                continue

            effect = cash_effect(signed)
            totals[activity] += effect
            if want_rows:
                rows[activity].append({
                    'account_id': str(account_id),
                    'code': account.code or '',
                    'name': account.name,
                    'amount': money(effect),
                    '_sort': abs(effect),
                })

        return totals, cash_movement, rows

    def _cash_balance(self, gl, activities, as_of):
        cash_ids = [
            account_id for account_id, activity in activities.items() if activity == CASH
        ]
        if not cash_ids or as_of is None:
            return ZERO
        return to_decimal(gl.total_balance(cash_ids, as_of))


@register
class CashflowProvider(CashflowBase):
    """`finance.cashflow` -- the three sections over the selected period."""

    key = 'finance.cashflow'
    widget = 'finance.cashflow'

    ai_summary = (
        'Operating, investing and financing cash flow for the selected period, '
        'reconciled to the movement in the cash accounts.'
    )
    ai_metrics = (
        AIMetric('opening_cash', unit='amount'),
        AIMetric('closing_cash', unit='amount'),
        AIMetric('net_change', unit='amount'),
        AIMetric('cash_movement', unit='amount'),
        AIMetric('variance', unit='amount'),
        AIMetric('reconciles', unit='boolean'),
        AIMetric('cash_account_count', unit='count'),
    )

    def build(self):
        refusal = self.guard(sections=[], net_change=None)
        if refusal is not None:
            return refusal

        date_from, date_to = self.window()
        gl = self.gl()
        tree, activities = self._tree_and_activities()

        totals, cash_movement, rows = self._totals_for(
            gl, tree, activities, date_from, date_to, want_rows=True)

        net_change = sum(totals[section] for section in SECTIONS)
        # Opening is the balance the day BEFORE the window: an entry dated on
        # the opening day belongs to the period's movement, not its opening
        # balance. `GLQuery` draws the same distinction between
        # `opening_balances` (strictly `<`) and `balances_as_of` (`<=`).
        opening_cash = self._cash_balance(gl, activities, date_from - timedelta(days=1))
        closing_cash = self._cash_balance(gl, activities, date_to)
        variance = net_change - cash_movement

        sections = []
        for section in SECTIONS:
            ranked = sorted(rows[section], key=lambda row: -row['_sort'])[:TOP_N]
            for row in ranked:
                row.pop('_sort', None)
            sections.append({
                'activity': section,
                'label': ACTIVITY_LABELS[section],
                'amount': money(totals[section]),
                'rows': ranked,
                'truncated': max(0, len(rows[section]) - len(ranked)),
            })

        return self.ok(
            window=self.window_block(date_from, date_to),
            sections=sections,
            opening_cash=money(opening_cash),
            closing_cash=money(closing_cash),
            net_change=money(net_change),
            cash_movement=money(cash_movement),
            variance=money(variance),
            reconciles=abs(variance) < to_decimal('0.01'),
            cash_account_count=sum(1 for value in activities.values() if value == CASH),
            classification_note=CLASSIFICATION_NOTE,
            reconciliation_note=RECONCILES_NOTE,
            basis=self.basis,
        )


@register
class CashflowSeriesProvider(CashflowBase):
    """`finance.cashflow_series` -- the same three numbers, per bucket."""

    key = 'finance.cashflow_series'
    widget = 'finance.cashflow_series'

    ai_summary = (
        'The same operating/investing/financing cash flow per bucket across '
        'the window, so the company\'s cash trend can be read as a series.'
    )

    def build(self):
        refusal = self.guard(buckets=[])
        if refusal is not None:
            return refusal

        date_from, date_to = self.window()
        granularity = self.granularity()
        spans = list(periods.iter_buckets(date_from, date_to, granularity))

        # Each bucket costs its own grouped query, so the length is capped
        # rather than left to the caller. A 400-point chart is unreadable even
        # when it is affordable, so the useful answer is to say which control
        # to move.
        if len(spans) > MAX_BUCKETS:
            raise BadParameter(
                f'That range needs {len(spans)} buckets at {granularity} '
                f'granularity, and this chart draws at most {MAX_BUCKETS}. '
                f'Choose a coarser granularity or a shorter period.'
            )

        gl = self.gl()
        tree, activities = self._tree_and_activities()

        # The running cash balance starts where the window starts, so the
        # closing line is continuous with the opening figure the other widget
        # reports rather than from zero.
        running_cash = self._cash_balance(gl, activities, date_from - timedelta(days=1))

        buckets = []
        for start, end in spans:
            totals, cash_movement, _ = self._totals_for(
                gl, tree, activities, start, end, want_rows=False)
            net = sum(totals[section] for section in SECTIONS)
            running_cash += cash_movement
            buckets.append({
                'bucket': periods.bucket_label(start, granularity),
                'label': periods.bucket_display(start, granularity),
                'from': start.isoformat(),
                'to': end.isoformat(),
                'operating': money(totals[OPERATING]),
                'investing': money(totals[INVESTING]),
                'financing': money(totals[FINANCING]),
                'net': money(net),
                'closing_cash': money(running_cash),
            })

        return self.ok(
            granularity=granularity,
            window=self.window_block(date_from, date_to),
            buckets=buckets,
            classification_note=CLASSIFICATION_NOTE,
            basis=self.basis,
        )

    def cache_extra(self):
        # The bucket size changes every row in the answer, and it is not part of
        # the standard key on a provider that resolves it from the span.
        return {'granularity': self.granularity()}
