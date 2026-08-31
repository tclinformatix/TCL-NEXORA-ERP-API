"""
A8 — Project Cash Flow, plan against actual.

Planned inflow and outflow per period (``CashflowBucket``, from the budget's
cash-flow plan) set beside what actually moved through the ledger's cash and
bank accounts in the same buckets.

Two things make this honest rather than decorative:

* The two series are merged on **bucket date**, not on index — a plan bucket and
  an actual bucket that happen to be the Nth of their own list are frequently
  different months, and pairing by position would silently mis-state every
  variance. :func:`metrics.merge_series` aligns them and zero-fills gaps.
* An actual with no plan behind it is kept, not dropped. That is precisely the
  unplanned spend a cash-flow report exists to surface.
"""

from django.db.models import Q

from ..base import (
    FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_date, fmt_number, info_section,
    merge_series, note_section, pct, period_series, project_scope, running_total,
    table_section,
)
from ..catalogue.registry import window_days

#: Cash and bank accounts are assets, so a receipt is a debit and a payment a
#: credit — the report signs them accordingly.
CASH_ACCOUNT_TYPES = ('ASSET',)
#: Fallback naming for cash-on-hand, which has no model to hang off the way a
#: bank account does. Only ever *widens* the exact set below.
CASH_ACCOUNT_HINTS = ('cash in hand', 'petty cash', 'cash at bank', 'cash')

DETAIL_COLUMNS = [
    column('period', 'Period', width=1.2, excel_width=18),
    column('plan_in', 'Planned In', FMT_MONEY, width=1.1),
    column('plan_out', 'Planned Out', FMT_MONEY, width=1.1),
    column('plan_net', 'Planned Net', FMT_MONEY, width=1.1,
           formula='={plan_in}-{plan_out}'),
    column('actual_in', 'Actual In', FMT_MONEY, width=1.1),
    column('actual_out', 'Actual Out', FMT_MONEY, width=1.1),
    column('actual_net', 'Actual Net', FMT_MONEY, width=1.1,
           formula='={actual_in}-{actual_out}'),
    column('variance', 'Variance', FMT_MONEY, width=1.1,
           formula='={actual_net}-{plan_net}'),
    column('cumulative', 'Cumulative Actual', FMT_MONEY, width=1.2),
]


class ProjectCashflowReport(BaseProjectReport):

    REPORT_NAME = 'Project Cash Flow — Plan vs Actual'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Cash Flow'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-cashflow'))
        period = (params.get('period') or 'month').strip().lower()
        if period not in ('day', 'week', 'month'):
            period = 'month'

        buckets = project_scope.cashflow_buckets(company, project, date_from, date_to)
        plan = period_series(buckets, 'bucket_date',
                             {'plan_in': 'inflow_amount', 'plan_out': 'outflow_amount'},
                             period=period)

        cash_lines = project_scope.gl_lines(
            company, project, date_from, date_to,
            account_types=CASH_ACCOUNT_TYPES).filter(self._cash_account_q(company))
        actual = period_series(cash_lines, 'entry__date',
                               {'actual_in': 'debit', 'actual_out': 'credit'},
                               period=period)

        rows = merge_series((plan, ('plan_in', 'plan_out')),
                            (actual, ('actual_in', 'actual_out')))
        for row in rows:
            row['plan_net'] = row['plan_in'] - row['plan_out']
            row['actual_net'] = row['actual_in'] - row['actual_out']
            row['variance'] = row['actual_net'] - row['plan_net']
        running_total(rows, 'actual_net', 'cumulative')

        plan_net = sum((r['plan_net'] for r in rows), ZERO)
        actual_net = sum((r['actual_net'] for r in rows), ZERO)
        actual_in = sum((r['actual_in'] for r in rows), ZERO)
        actual_out = sum((r['actual_out'] for r in rows), ZERO)
        unplanned = sum((1 for r in rows if r['plan_in'] == ZERO and r['plan_out'] == ZERO
                         and (r['actual_in'] or r['actual_out'])), 0)

        sections = [
            cards_section([
                card('Actual Inflow', fmt_number(actual_in), color='success',
                     excel_sum='actual_in'),
                card('Actual Outflow', fmt_number(actual_out), color='warning',
                     excel_sum='actual_out'),
                card('Actual Net', fmt_number(actual_net),
                     color='success' if actual_net >= ZERO else 'danger'),
                card('Planned Net', fmt_number(plan_net), color='primary'),
                card('Variance', fmt_number(actual_net - plan_net),
                     color='danger' if actual_net < plan_net else 'success'),
                card('Achievement', fmt_number(pct(actual_net, plan_net)),
                     color='info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'bucket': period.title(),
                'plan_source': ('Cash-flow plan buckets' if plan
                                else 'No cash-flow plan exists for this project'),
                'actual_source': 'GL-tagged bank accounts, plus cash accounts by name',
                'unplanned_buckets': unplanned,
            }),
            breakdown_section(
                header='Planned against Actual Net',
                rows=rows,
                columns=[
                    column('period', 'Period', width=1.2, excel_width=18),
                    column('plan_net', 'Planned Net', FMT_MONEY, width=1.2),
                    column('actual_net', 'Actual Net', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'period', None, title='Plan vs Actual',
                            series=[('plan_net', 'Planned'), ('actual_net', 'Actual')]),
                empty_text='No planned or actual cash movement in this period.',
            ),
            breakdown_section(
                header='Cumulative Cash Position',
                rows=rows,
                columns=[
                    column('period', 'Period', width=1.2, excel_width=18),
                    column('cumulative', 'Cumulative Actual', FMT_MONEY, width=1.4),
                ],
                chart=chart('line', 'period', 'cumulative', title='Cumulative Net Cash'),
                empty_text='No actual cash movement in this period.',
            ),
            table_section(
                header='Cash Flow — Plan vs Actual by Period',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('plan_in', 'plan_out', 'plan_net', 'actual_in', 'actual_out',
                         'actual_net', 'variance')},
                empty_text='No cash movement, planned or actual, in this period.',
            ),
            note_section(
                'Actual cash is the movement on the project\'s cash and bank accounts in '
                'the general ledger — a debit is money in, a credit money out. Bank '
                'accounts are identified by their tagged ledger account, so that set is '
                'exact; cash-on-hand accounts have no such link and are matched by name, '
                'so a bank account with no ledger account tagged against it will be '
                'missing here. Plan and '
                'actual are aligned on the calendar bucket, never on position in the list, '
                'so a month present in one series and absent from the other still lines up '
                'and shows as variance rather than shifting every later row. Periods with '
                'actual movement and no plan behind them are counted in the parameters '
                'above: they are unplanned spend, which is the thing this report is for.',
                header='How plan and actual are matched',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _cash_account_q(company):
        """
        Which accounts count as cash.

        The chart of accounts has no "is a cash account" flag, but bank accounts
        do carry an exact GL link (``BankAccount.tagged_ledger_account``), so
        that set is used directly rather than guessed at. Cash on hand has no
        equivalent model to hang off, so it is matched by name as a *widening*
        fallback — it can only add accounts the exact set missed, never replace
        it. Untagged bank accounts are the one gap, and the report names its
        basis in the parameters so a short total is explainable rather than
        mysterious.
        """
        from accounting.bank_management.models import BankAccount

        tagged = list(
            BankAccount.objects.filter(company=company, tagged_ledger_account__isnull=False)
            .values_list('tagged_ledger_account_id', flat=True)
        )
        condition = Q(account_id__in=tagged) if tagged else Q()
        for hint in CASH_ACCOUNT_HINTS:
            condition |= Q(account__name__icontains=hint)
        return condition
