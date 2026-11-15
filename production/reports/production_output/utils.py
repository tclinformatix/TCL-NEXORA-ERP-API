"""Production Output — posted receipt lines in the period, at the standard value they went into stock at."""
from collections import OrderedDict

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, info_section,
    table_section,
)
from ..base.rows import output_rows

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('receipt_no', 'Receipt', width=1.1, excel_width=20),
    column('order_no', 'Order', width=1.1, excel_width=20),
    column('item_name', 'Item', width=1.6, excel_width=30),
    column('role', 'Output', width=0.8),
    column('quantity', 'Qty', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('unit_value', 'Std Unit', FMT_MONEY, width=0.8),
    column('value', 'Std Value', FMT_MONEY, width=0.9),
    column('qc_state', 'QC', width=0.8),
]


def by_item(rows):
    groups = OrderedDict()
    for r in rows:
        g = groups.setdefault((r['item_id'], r['role_code']), {
            'label': r['item_name'], 'role': r['role'], 'uom': r['uom'], 'receipts': set(), 'quantity': ZERO,
            'value': ZERO})
        g['receipts'].add(r['receipt_no'])
        g['quantity'] += r['quantity']
        g['value'] += r['value']
    result = [{**g, 'receipts': len(g['receipts'])} for g in groups.values()]
    result.sort(key=lambda g: -g['value'])
    return result


class ProductionOutputReport(BaseProductionReport):
    REPORT_NAME = 'Production Output'
    SHEET_TITLE = 'Output'

    def build(self, params):
        from production.production_order.models import OutputRole
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        role = ctx.choice_param(params, 'output_role', OutputRole.values)
        date_from, date_to = ctx.date_range(params, default_days=30)
        rows = output_rows(company, date_from, date_to, item=item, role=role)
        main = [r for r in rows if r['role_code'] == OutputRole.MAIN]
        total = sum((r['value'] for r in rows), ZERO)
        sections = [
            cards_section([
                card('Output at Standard', fmt_number(total), color='success', excel_sum='value'),
                card('Main Product Value', fmt_number(sum((r['value'] for r in main), ZERO)), color='primary'),
                card('Receipts', fmt_int(len({r['receipt_no'] for r in rows})), color='info', fmt='int'),
                card('Orders', fmt_int(len({r['order_no'] for r in rows})), color='secondary', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (receipt date)',
                'product': item.name if item else 'All',
                'counted': 'Posted receipts; lines still in QC quarantine are included (they are in stock)',
                'value': 'Standard unit cost frozen at release (recovery value for by-products and scrap)',
            }),
            breakdown_section(
                header='Output by item', rows=by_item(rows),
                columns=[column('label', 'Item', width=1.8, excel_width=30), column('role', 'Output', width=0.8),
                         column('receipts', 'Receipts', 'int', width=0.6),
                         column('quantity', 'Qty', FMT_NUMBER, width=0.8), column('uom', 'UoM', width=0.5),
                         column('value', 'Std Value', FMT_MONEY, width=1.0)],
                chart=chart('bar', 'label', 'value', title='By item'), share_column='value',
                empty_text='No production output posted in this period.'),
            table_section(header='Receipt lines', columns=COLUMNS, rows=rows, totals={'value': 'sum'},
                          empty_text='No production output posted in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
