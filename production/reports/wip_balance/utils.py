"""WIP Balance — each open order's work in progress as at a date, tied out to the WIP account."""
from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProductionReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.rows import wip_ledger, wip_rows

COLUMNS = [
    column('planned_start', 'Planned Start', FMT_DATE, width=0.8),
    column('order_no', 'Order', width=1.0, excel_width=20),
    column('item_name', 'Product', width=1.4, excel_width=28),
    column('status', 'Status', width=0.7),
    column('quantity', 'Planned', FMT_NUMBER, width=0.7),
    column('received_quantity', 'Received', FMT_NUMBER, width=0.7),
    column('uom', 'UoM', width=0.5),
    column('material', 'Material', FMT_MONEY, width=0.9),
    column('conversion', 'Conversion', FMT_MONEY, width=0.9),
    column('output', 'Output', FMT_MONEY, width=0.9),
    column('variance_cleared', 'Variance Cleared', FMT_MONEY, width=0.9),
    column('wip', 'WIP', FMT_MONEY, width=0.9),
]

TIE_COLUMNS = [column('label', 'Line', width=3.0, excel_width=48), column('amount', 'Amount', FMT_MONEY, width=1.0)]


def tie_out(documents, ledger, include_unposted):
    """``(ledger figure counted, difference, rows)`` — all ``None`` / empty without a WIP account."""
    if ledger is None:
        return None, None, []
    in_ledger = ledger['posted'] + (ledger['pending'] if include_unposted else ZERO)
    difference = documents - in_ledger
    rows = [
        {'label': 'WIP per production documents (this report)', 'amount': documents},
        {'label': f"WIP account {ledger['account'].code} {ledger['account'].name} — posted", 'amount': ledger['posted']},
        {'label': 'WIP account — vouchers awaiting posting'
                  + ('' if include_unposted else ' (not counted; tick "include vouchers awaiting posting")'),
         'amount': ledger['pending']},
        {'label': 'Difference (documents − ledger counted)', 'amount': difference},
    ]
    return in_ledger, difference, rows


class WIPBalanceReport(BaseProductionReport):
    REPORT_NAME = 'WIP Balance'
    SHEET_TITLE = 'WIP Balance'

    def build(self, params):
        from accounting.reports.base.domain import PROVISIONAL_NOTE
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        as_of = ctx.as_of(params)
        include_unposted = ctx.include_unposted(params)
        rows = wip_rows(company, as_of, item=item)
        documents = sum((r['wip'] for r in rows), ZERO)
        ledger = wip_ledger(company, as_of) if item is None else None
        in_ledger, difference, tie_rows = tie_out(documents, ledger, include_unposted)
        sections = []
        if include_unposted:
            sections.append(note_section(PROVISIONAL_NOTE, header='Provisional'))
        sections += [
            cards_section([
                card('WIP (documents)', fmt_number(documents), color='primary', excel_sum='wip'),
                card('Open Orders', fmt_int(len(rows)), color='info', fmt='int'),
                card('WIP Account', fmt_number(in_ledger) if ledger else '—', color='secondary',
                     fmt='number' if ledger else 'text'),
                card('Difference', fmt_number(difference) if ledger else '—',
                     color='warning' if difference else 'success', fmt='number' if ledger else 'text'),
            ]),
            info_section({
                'company': company.company_name,
                'as at': fmt_date(as_of),
                'product': item.name if item else 'All',
                'work in progress': 'Posted issues (net of returns) + conversion logged − output received − variance cleared at '
                       'close, dated up to the as-at date',
                'ledger basis': 'Posted and vouchers awaiting posting' if include_unposted else 'Posted only',
            }),
            table_section(header='WIP by order', columns=COLUMNS, rows=rows,
                          totals={'material': 'sum', 'conversion': 'sum', 'output': 'sum',
                                  'variance_cleared': 'sum', 'wip': 'sum'},
                          empty_text='No production order holds WIP at this date.'),
        ]
        if tie_rows:
            sections.append(table_section(header='Tie-out to the ledger', columns=TIE_COLUMNS, rows=tie_rows,
                                          serial=False))
        elif item is not None:
            sections.append(note_section('The ledger tie-out covers the whole company; clear the product filter '
                                         'to see it.'))
        else:
            sections.append(note_section('Production accounting has no WIP account yet, so there is no ledger '
                                         'figure to tie out to.'))
        return {'company': company, 'sub_title': f'As at {fmt_date(as_of)}', 'sections': sections}
