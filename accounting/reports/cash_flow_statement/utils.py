"""
Cash Flow Statement — indirect method.

Structure: the period's result, then the non-cash and working-capital movements that reconcile
it to cash, then investing and financing flows, then the movement in cash itself.

Every line is one account's period movement expressed as its cash effect,
:func:`~..base.cashflow.cash_effect` — always ``-Δ``, whatever the account's nature. Because
double entry guarantees ``Σ Δ = 0``, the three sections must sum to the actual movement on the
cash and bank accounts. The report states that reconciliation explicitly and flags a non-zero
variance as a defect in the classifier rather than in the ledger, because the ledger cannot
produce one.

What this statement does and does not claim
---------------------------------------------
It claims to show every cash movement, correctly totalled, grouped by a classification derived
from the account mappings the system already maintains (see
:mod:`accounting.reports.base.cashflow`). It does **not** claim that every line sits in the
section a reviewer would choose — a chart with no fixed-asset GL config, for instance, leaves
asset purchases in operating, where they will visibly distort working capital. The note on the
face of the report says so, and the planned per-account override is the remedy.
"""

from ..base import (
    BASE_CURRENCY_NOTE, FMT_MONEY, PROVISIONAL_NOTE, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, fmt_date, fmt_number, group_row,
    info_section, note_section, subtotal_row, table_section,
)
from ..base.cashflow import (
    ACTIVITY_LABELS, CASH, FINANCING, INVESTING, OPERATING, cash_effect, classify,
    is_profit_loss,
)

DETAIL_COLUMNS = [
    column('code', 'Code', width=0.7, excel_width=13),
    column('particulars', 'Particulars', width=3.4, excel_width=52),
    column('amount', 'Cash Effect', FMT_MONEY, width=1.3),
]

SUMMARY_COLUMNS = [
    column('activity', 'Activity', width=1.8, excel_width=28),
    column('amount', 'Net Cash Flow', FMT_MONEY, width=1.4),
]

RESULT_LABEL = 'Result for the period (profit or loss)'
WORKING_CAPITAL_LABEL = 'Adjustments and working capital movements'


class CashFlowStatementReport(BaseAccountingReport):

    REPORT_NAME = 'Cash Flow Statement'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Cash Flow'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        include_unposted = ctx.include_unposted(params)

        tree = AccountTree(company, scope)
        gl = GLQuery(company, scope, include_unposted=include_unposted)

        movements = gl.period_movements(date_from, date_to)
        activities = classify(company, tree.by_id.keys())

        rows, section_totals, cash_movement = self._body(tree, movements, activities)

        net_change = (section_totals[OPERATING] + section_totals[INVESTING]
                      + section_totals[FINANCING])
        opening_cash = _cash_balance(gl, tree, activities, _day_before(date_from))
        closing_cash = _cash_balance(gl, tree, activities, date_to)
        variance = net_change - cash_movement

        rows.extend(_reconciliation_rows(opening_cash, net_change, closing_cash))

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'method': 'Indirect',
            'cash_accounts': f'{sum(1 for value in activities.values() if value == CASH)} '
                             f'account(s) classified as cash or cash equivalent',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        summary = [
            {'activity': ACTIVITY_LABELS[activity], 'amount': section_totals[activity]}
            for activity in (OPERATING, INVESTING, FINANCING)
        ]

        sections = [
            cards_section([
                card('Opening Cash', fmt_number(opening_cash), color='muted'),
                card('Net Cash from Operating', fmt_number(section_totals[OPERATING]),
                     color='success' if section_totals[OPERATING] >= ZERO else 'danger'),
                card('Net Cash from Investing', fmt_number(section_totals[INVESTING]),
                     color='info'),
                card('Net Cash from Financing', fmt_number(section_totals[FINANCING]),
                     color='warning'),
                card('Net Change in Cash', fmt_number(net_change),
                     color='success' if net_change >= ZERO else 'danger'),
                card('Closing Cash', fmt_number(closing_cash), color='primary'),
            ]),
            info_section(info),
            breakdown_section(
                header='Net Cash Flow by Activity',
                rows=summary,
                columns=SUMMARY_COLUMNS,
                chart=chart('bar', 'activity', 'amount', title='Net cash flow by activity'),
                totals={'amount': 'sum'},
            ),
            table_section(
                header='Statement of Cash Flows',
                columns=DETAIL_COLUMNS,
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='No account moved during the selected period.',
            ),
            note_section(_variance_note(variance), header='Reconciliation'),
            note_section(
                'Accounts are classified from the mappings the system already maintains — bank '
                'accounts\' tagged ledger accounts, the fixed-asset and treasury GL configs, and '
                'the loan liability accounts — with everything else treated as operating. A '
                'company that has not configured its fixed-asset GL accounts will see asset '
                'purchases fall into operating, which distorts working capital without changing '
                'the net movement in cash.',
                header='How accounts were classified'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _body(tree, movements, activities):
        """
        One band per activity, each line an account's cash effect.

        Operating is split in two — the result for the period, then the adjustments and working
        capital movements that reconcile it — because that split is what makes the indirect
        method readable. Both halves are still just sums of ``-Δ``, so the arithmetic is
        untouched by the presentation.
        """
        buckets = {OPERATING: {'result': [], 'working': []}, INVESTING: [], FINANCING: []}
        totals = {OPERATING: ZERO, INVESTING: ZERO, FINANCING: ZERO}
        cash_movement = ZERO

        for account_id, account in tree.by_id.items():
            debit, credit = movements.get(account_id, (ZERO, ZERO))
            signed = debit - credit
            if not signed:
                continue

            activity = activities.get(account_id, OPERATING)
            effect = cash_effect(signed)

            if activity == CASH:
                cash_movement += signed
                continue

            row = {
                'code': account.code or '',
                'particulars': f'    {account.name}',
                'amount': effect,
            }
            if activity == OPERATING:
                key = 'result' if is_profit_loss(account) else 'working'
                buckets[OPERATING][key].append(row)
            else:
                buckets[activity].append(row)
            totals[activity] += effect

        rows = []
        result_rows = buckets[OPERATING]['result']
        working_rows = buckets[OPERATING]['working']
        if result_rows or working_rows:
            rows.append(group_row(ACTIVITY_LABELS[OPERATING].upper(), level=0))
            if result_rows:
                rows.append(group_row(RESULT_LABEL, level=1))
                rows.extend(_sorted(result_rows))
                rows.append(subtotal_row(
                    f'    Subtotal — {RESULT_LABEL}',
                    {'amount': sum(row['amount'] for row in result_rows)}, level=1))
            if working_rows:
                rows.append(group_row(WORKING_CAPITAL_LABEL, level=1))
                rows.extend(_sorted(working_rows))
                rows.append(subtotal_row(
                    f'    Subtotal — {WORKING_CAPITAL_LABEL}',
                    {'amount': sum(row['amount'] for row in working_rows)}, level=1))
            rows.append(subtotal_row(f'Net cash from {ACTIVITY_LABELS[OPERATING].lower()}',
                                     {'amount': totals[OPERATING]}, level=0))

        for activity in (INVESTING, FINANCING):
            if not buckets[activity]:
                continue
            rows.append(group_row(ACTIVITY_LABELS[activity].upper(), level=0))
            rows.extend(_sorted(buckets[activity]))
            rows.append(subtotal_row(f'Net cash from {ACTIVITY_LABELS[activity].lower()}',
                                     {'amount': totals[activity]}, level=0))

        return rows, totals, cash_movement


def _sorted(rows):
    """Largest absolute effect first — the movements that explain the period, at the top."""
    return sorted(rows, key=lambda row: -abs(row['amount']))


def _cash_balance(gl, tree, activities, as_of):
    cash_ids = [account_id for account_id, activity in activities.items() if activity == CASH]
    if not cash_ids or as_of is None:
        return ZERO
    return gl.total_balance(cash_ids, as_of)


def _reconciliation_rows(opening, net_change, closing):
    """
    The closing band. Deliberately ordinary rows rather than a subtotal marker: an Excel
    ``SUBTOTAL`` over this band would add the opening balance to the movement and to the closing
    balance, producing a number that means nothing.
    """
    return [
        group_row('CASH AND CASH EQUIVALENTS', level=0),
        {'code': '', 'particulars': '    Cash at the beginning of the period', 'amount': opening},
        {'code': '', 'particulars': '    Net increase / (decrease) in cash', 'amount': net_change},
        {'code': '', 'particulars': '    Cash at the end of the period', 'amount': closing},
    ]


def _day_before(value):
    from datetime import timedelta
    return value - timedelta(days=1) if value else None


def _variance_note(variance):
    if variance == ZERO:
        return ('The three activity sections sum exactly to the movement on the cash and bank '
                'accounts. Double entry guarantees this, so a difference here would indicate a '
                'defect in how accounts were classified, not an error in the ledger.')
    return (f'The activity sections differ from the movement on the cash accounts by '
            f'{fmt_number(variance)}. Double entry makes this impossible when every account is '
            f'classified exactly once, so treat it as a defect in the classification rules and '
            f'report it — the underlying ledger is not at fault.')
