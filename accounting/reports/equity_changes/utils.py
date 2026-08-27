"""
Statement of Changes in Equity — the bridge between two balance sheets.

Opening equity, every movement on every equity account during the period, the profit or loss
recognised, and closing equity. Read alongside two Balance Sheets it explains the whole of the
difference between them.

Because nothing closes the year (domain trap 5), the profit line here is derived exactly as it is
on the Balance Sheet, via :func:`~..base.statement.equity_completion_amounts`. Retained earnings
brought forward is the same calculation run from inception to the day before the period opened.
The two reports cannot disagree, because there is only one calculation.
"""

from ..base import (
    BASE_CURRENCY_NOTE, EQUITY_TYPES, FMT_MONEY, PROVISIONAL_NOTE, RETAINED_EARNINGS_NOTE, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, column, fmt_date, fmt_number, group_row, info_section, note_section,
    presentation_values, subtotal_row, table_section,
)
from ..base.gl import account_figures, own_account_figures
from ..base.statement import (
    EQUITY_COMPLETION_LABELS, build_hierarchy_rows, equity_completion_amounts, section_root_ids,
    section_total,
)

NUMERIC_KEYS = ('opening', 'increase', 'decrease', 'closing')

DETAIL_COLUMNS = [
    column('code', 'Code', width=0.7, excel_width=14),
    column('particulars', 'Particulars', width=2.8, excel_width=46),
    column('opening', 'Opening', FMT_MONEY, width=1.2),
    column('increase', 'Increase', FMT_MONEY, width=1.2),
    column('decrease', 'Decrease', FMT_MONEY, width=1.2),
    # Correct on every row including consolidated ones: closing is opening plus the net movement,
    # and each of the three inputs rolls up by summation, so the identity survives the roll-up.
    column('closing', 'Closing', FMT_MONEY, width=1.2,
           formula='={opening}+{increase}-{decrease}'),
]


class EquityChangesReport(BaseAccountingReport):

    REPORT_NAME = 'Statement of Changes in Equity'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Changes in Equity'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        depth = ctx.depth(params)
        include_unposted = ctx.include_unposted(params)

        tree = AccountTree(company, scope, account_types=EQUITY_TYPES)
        gl = GLQuery(company, scope, include_unposted=include_unposted)

        rolled = _equity_values(tree, account_figures(tree, gl, date_from, date_to))
        own = _equity_values(tree, own_account_figures(gl, date_from, date_to, tree.by_id))

        root_ids = section_root_ids(tree, EQUITY_TYPES)
        rows = build_hierarchy_rows(
            tree, root_ids, rolled, own,
            depth=depth, include_zero=False, numeric_keys=NUMERIC_KEYS, start_level=1)
        posted_total = {
            key: section_total(tree, root_ids, rolled, key) for key in NUMERIC_KEYS
        }

        brought_forward, for_the_period = equity_completion_amounts(
            ctx, gl, company, scope, date_from, date_to)
        derived_rows, derived_total = _derived_rows(brought_forward, for_the_period)

        totals = {key: posted_total[key] + derived_total[key] for key in NUMERIC_KEYS}

        # Both bands nest inside one outer banner so the closing grand total has a banner to
        # close. Without it the Excel renderer would resolve its =SUBTOTAL(9, …) range from the
        # top of the table rather than from this banner — correct here only by accident, and
        # wrong the moment another band is added above.
        body = [group_row('EQUITY', level=0)]
        if rows:
            body.append(group_row('EQUITY ACCOUNTS', level=1))
            body.extend(rows)
            body.append(subtotal_row('Total posted equity', posted_total, level=1))
        body.append(group_row('RESERVES DERIVED FROM PROFIT OR LOSS', level=1))
        body.extend(derived_rows)
        body.append(subtotal_row('Total derived reserves', derived_total, level=1))
        body.append(subtotal_row('TOTAL EQUITY', totals, level=0, grand=True))

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'detail_level': _depth_label(depth),
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        sections = [
            cards_section([
                card('Opening Equity', fmt_number(totals['opening']), color='muted'),
                card('Increases', fmt_number(totals['increase']), color='success',
                     excel_sum='increase'),
                card('Decreases', fmt_number(totals['decrease']), color='danger',
                     excel_sum='decrease'),
                card('Closing Equity', fmt_number(totals['closing']), color='primary'),
                card('Profit / (Loss) for the Period', fmt_number(for_the_period),
                     color='success' if for_the_period >= ZERO else 'danger'),
            ]),
            info_section(info),
            table_section(
                header='Statement of Changes in Equity',
                columns=DETAIL_COLUMNS,
                rows=body,
                totals={key: 'sum' for key in NUMERIC_KEYS},
                grouped=True,
                serial=False,
                empty_text='No equity account carries a balance or a movement in this period.',
            ),
            note_section(RETAINED_EARNINGS_NOTE, header='Where the derived reserves come from'),
            note_section(
                'Closing equity here equals Total Equity on a Balance Sheet run to the same end '
                'date, and the profit line equals the Income Statement bottom line for the same '
                'window. All three come from the same calculation.',
                header='Cross-checking'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }


def _equity_values(tree, figures):
    """
    Equity figures as opening / increase / decrease / closing.

    For a credit-nature account a credit is an increase and a debit a decrease, so the two
    movement columns are the raw credit and debit totals rather than sign-flipped balances. That
    keeps every figure positive and additive up the hierarchy, which is what lets the closing
    column be a live formula.
    """
    balances = presentation_values(tree, figures, keys=('opening', 'closing'))

    def rolled(account_id):
        figure = figures.get(account_id) or {}
        position = balances(account_id)
        return {
            'opening': position['opening'],
            'increase': figure.get('credit', ZERO),
            'decrease': figure.get('debit', ZERO),
            'closing': position['closing'],
        }
    return rolled


def _derived_rows(brought_forward, for_the_period):
    """
    The two derived reserve lines in movement form.

    Brought forward is an opening position that does not move; the period result is a movement
    with no opening. Splitting the result into the increase or decrease column keeps every figure
    positive, so the closing formula on each row still reads opening + increase - decrease.
    """
    increase = for_the_period if for_the_period >= ZERO else ZERO
    decrease = -for_the_period if for_the_period < ZERO else ZERO
    rows = [
        {'code': '', 'particulars': '    ' + EQUITY_COMPLETION_LABELS[0],
         'opening': brought_forward, 'increase': ZERO, 'decrease': ZERO,
         'closing': brought_forward},
        {'code': '', 'particulars': '    ' + EQUITY_COMPLETION_LABELS[1],
         'opening': ZERO, 'increase': increase, 'decrease': decrease,
         'closing': for_the_period},
    ]
    total = {
        'opening': brought_forward,
        'increase': increase,
        'decrease': decrease,
        'closing': brought_forward + for_the_period,
    }
    return rows, total


def _depth_label(depth):
    return {1: 'Summary (top level)', 2: 'Standard (2 levels)',
            3: 'Detailed (3 levels)'}.get(depth, 'Full (every account)')
