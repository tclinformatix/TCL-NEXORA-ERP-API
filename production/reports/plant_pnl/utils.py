"""
Plant Notional P&L — each plant (a work center's cost center) as a profit center: revenue, internal transfers
to own projects at memo value, and expense, with notional profit. ``profit_center_pnl`` narrowed to plants.
"""
from ..base import (
    FMT_MONEY, FMT_PERCENT, BaseProductionReport,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_number, fmt_percent, info_section,
    note_section, table_section,
)
from ..base.rows import plant_pnl

COLUMNS = [
    column('cost_center', 'Plant Cost Center', width=1.6, excel_width=30),
    column('revenue', 'Revenue', FMT_MONEY, width=1.0),
    column('internal_transfers', 'Internal Transfers', FMT_MONEY, width=1.0),
    column('expense', 'Expense', FMT_MONEY, width=1.0),
    column('notional_profit', 'Notional Profit', FMT_MONEY, width=1.0),
    column('margin_percent', 'Margin %', FMT_PERCENT, width=0.6),
]


class PlantPnLReport(BaseProductionReport):
    REPORT_NAME = 'Plant Notional P&L'
    SHEET_TITLE = 'Plant P&L'
    IS_LANDSCAPE = False

    def build(self, params):
        from accounting.reports.base.domain import PROVISIONAL_NOTE
        ctx = self.ctx
        company = ctx.resolve_company(params)
        date_from, date_to = ctx.date_range(params, default_days=30)
        include_unposted = ctx.include_unposted(params)
        result = plant_pnl(company, date_from, date_to, include_unposted=include_unposted)
        rows, t = result['rows'], result['totals']
        sections = [note_section(PROVISIONAL_NOTE, header='Provisional')] if include_unposted else []
        sections += [
            cards_section([
                card('Revenue + Transfers', fmt_number(t['revenue'] + t['internal_transfers']), color='success'),
                card('Expense', fmt_number(t['expense']), color='danger', excel_sum='expense'),
                card('Notional Profit', fmt_number(t['notional_profit']), color='primary',
                     excel_sum='notional_profit'),
                card('Margin', fmt_percent(t['margin_percent']) if t['margin_percent'] is not None else '—',
                     color='info', fmt='text'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'plants': 'Cost centers of the work centers',
                'internal transfers': 'Deliveries to own projects at memo transfer value (not posted)',
                'ledger basis': 'Posted and vouchers awaiting posting' if include_unposted else 'Posted only',
            }),
        ]
        if not result['plant_count']:
            sections.append(note_section('No work center has a cost center yet, so there is no plant to report.'))
        sections += [
            breakdown_section(
                header='Notional profit by plant', rows=[{**r, 'label': r['cost_center']} for r in rows],
                columns=[column('label', 'Plant', width=1.8), column('notional_profit', 'Notional Profit',
                                                                      FMT_MONEY, width=1.0)],
                chart=chart('bar', 'label', 'notional_profit', title='Notional profit'),
                empty_text='Nothing booked on the plants\' cost centers in this period.'),
            table_section(header='Plants', columns=COLUMNS, rows=rows,
                          totals={'revenue': 'sum', 'internal_transfers': 'sum', 'expense': 'sum',
                                  'notional_profit': 'sum'},
                          empty_text='Nothing booked on the plants\' cost centers in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections, 'is_landscape': False}
