"""Yield — orders completed in the period: main product received against planned, other outputs, yield variance."""
from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, fmt_percent,
    info_section, table_section,
)
from ..base.rows import pct, yield_by_item, yield_rows

COLUMNS = [
    column('completed', 'Completed', FMT_DATE, width=0.8),
    column('order_no', 'Order', width=1.1, excel_width=20),
    column('item_name', 'Product', width=1.5, excel_width=28),
    column('quantity', 'Planned', FMT_NUMBER, width=0.8),
    column('received_quantity', 'Received', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('yield_percent', 'Yield %', FMT_PERCENT, width=0.6),
    column('by_product_planned', 'By-prod. Plan', FMT_NUMBER, width=0.8),
    column('by_product_received', 'By-prod. Recv', FMT_NUMBER, width=0.8),
    column('co_product_received', 'Co-prod. Recv', FMT_NUMBER, width=0.8),
    column('scrap_received', 'Scrap', FMT_NUMBER, width=0.6),
    column('yield_variance', 'Yield Variance', FMT_MONEY, width=0.9),
    column('status', 'Status', width=0.7),
]


def yield_summary(rows):
    planned = sum((r['planned_value'] for r in rows), ZERO)
    received = sum((r['received_value'] for r in rows), ZERO)
    return {'orders': len(rows), 'planned_value': planned, 'received_value': received,
            'value_yield_percent': pct(received, planned),
            'below_plan': sum(1 for r in rows if r['received_quantity'] < r['quantity']),
            'yield_variance': sum((r['yield_variance'] for r in rows), ZERO)}


class YieldReport(BaseProductionReport):
    REPORT_NAME = 'Yield'
    SHEET_TITLE = 'Yield'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        rows = yield_rows(company, date_from, date_to, item=item)
        s = yield_summary(rows)
        sections = [
            cards_section([
                card('Value Yield', fmt_percent(s['value_yield_percent']) if s['value_yield_percent'] is not None
                     else '—', color='success', fmt='text'),
                card('Orders Completed', fmt_int(s['orders']), color='primary', fmt='int'),
                card('Below Plan', fmt_int(s['below_plan']), color='warning', fmt='int'),
                card('Yield Variance', fmt_number(s['yield_variance']), color='danger', excel_sum='yield_variance'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (completion date)',
                'product': item.name if item else 'All',
                'value yield': 'Σ received × standard unit cost ÷ Σ planned × standard unit cost',
                'yield variance': 'From the cost sheet once closed, live before that; positive = adverse',
            }),
            breakdown_section(
                header='Yield by product', rows=yield_by_item(rows),
                columns=[column('label', 'Product', width=1.8, excel_width=30),
                         column('orders', 'Orders', 'int', width=0.6),
                         column('quantity', 'Planned', FMT_NUMBER, width=0.8),
                         column('received_quantity', 'Received', FMT_NUMBER, width=0.8),
                         column('uom', 'UoM', width=0.5),
                         column('yield_percent', 'Yield %', FMT_PERCENT, width=0.6),
                         column('yield_variance', 'Yield Variance', FMT_MONEY, width=0.9)],
                chart=chart('bar', 'label', 'yield_percent', title='Yield % by product'),
                empty_text='No orders completed in this period.'),
            table_section(header='Orders', columns=COLUMNS, rows=rows, totals={'yield_variance': 'sum'},
                          empty_text='No orders completed in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
