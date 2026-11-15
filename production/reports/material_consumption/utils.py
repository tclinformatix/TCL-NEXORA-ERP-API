"""Material Consumption vs BOM — standard quantity for the output received against what was issued."""
from ..base import (
    FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, info_section,
    table_section,
)
from ..base.rows import consumption_by_component, consumption_rows

COLUMNS = [
    column('order_no', 'Order', width=1.0, excel_width=20),
    column('product', 'Product', width=1.2, excel_width=24),
    column('component', 'Component', width=1.4, excel_width=28),
    column('uom', 'UoM', width=0.5),
    column('std_quantity', 'Std Qty', FMT_NUMBER, width=0.8),
    column('issued_quantity', 'Issued', FMT_NUMBER, width=0.8),
    column('quantity_variance', 'Qty Var.', FMT_NUMBER, width=0.7),
    column('quantity_variance_percent', 'Qty Var. %', FMT_PERCENT, width=0.6),
    column('std_value', 'Std Value', FMT_MONEY, width=0.8),
    column('issued_value', 'Issued Value', FMT_MONEY, width=0.8),
    column('usage_variance', 'Usage Var.', FMT_MONEY, width=0.8),
    column('price_variance', 'Price Var.', FMT_MONEY, width=0.8),
]


class MaterialConsumptionReport(BaseProductionReport):
    REPORT_NAME = 'Material Consumption vs BOM'
    SHEET_TITLE = 'Consumption'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        order = ctx.resolve_order(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        rows = consumption_rows(company, date_from, date_to, item=item, order=order)
        usage = sum((r['usage_variance'] for r in rows), ZERO)
        price = sum((r['price_variance'] for r in rows), ZERO)
        sections = [
            cards_section([
                card('Issued Value', fmt_number(sum((r['issued_value'] for r in rows), ZERO)), color='primary',
                     excel_sum='issued_value'),
                card('Usage Variance', fmt_number(usage), color='danger', excel_sum='usage_variance'),
                card('Price Variance', fmt_number(price), color='warning', excel_sum='price_variance'),
                card('Orders', fmt_int(len({r['order_no'] for r in rows})), color='info', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (completion date)',
                'product': item.name if item else 'All',
                'standard quantity': 'BOM quantity (scrap included) × the share of the order actually received',
                'usage variance': '(issued − standard qty) × standard unit cost; positive = adverse',
                'price variance': 'issued value − issued qty × standard unit cost',
            }),
            breakdown_section(
                header='By component', rows=consumption_by_component(rows),
                columns=[column('label', 'Component', width=1.8, excel_width=30),
                         column('orders', 'Orders', 'int', width=0.6), column('uom', 'UoM', width=0.5),
                         column('std_quantity', 'Std Qty', FMT_NUMBER, width=0.8),
                         column('issued_quantity', 'Issued', FMT_NUMBER, width=0.8),
                         column('quantity_variance_percent', 'Qty Var. %', FMT_PERCENT, width=0.6),
                         column('usage_variance', 'Usage Var.', FMT_MONEY, width=0.8),
                         column('price_variance', 'Price Var.', FMT_MONEY, width=0.8),
                         column('total_variance', 'Total Var.', FMT_MONEY, width=0.8)],
                chart=chart('bar', 'label', 'total_variance', title='Variance by component'),
                empty_text='No orders completed in this period.'),
            table_section(header='Components by order', columns=COLUMNS, rows=rows,
                          totals={'std_value': 'sum', 'issued_value': 'sum', 'usage_variance': 'sum',
                                  'price_variance': 'sum'},
                          empty_text='No orders completed in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
