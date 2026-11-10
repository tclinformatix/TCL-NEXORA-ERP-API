"""
Delivered, Not Invoiced — goods that left for a customer by the as-at date and are not billed by
then, valued at the order's net price. The figures are the month-end accrual's own
(``sales.revenue.utils.accrual_service.delivered_not_invoiced``), so the report is what the
accrual run would post.
"""
from django.utils import timezone

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)

COLUMNS = [
    column('order_no', 'Order No', width=1.1, excel_width=20),
    column('customer_name', 'Customer', width=1.7, excel_width=30),
    column('item_name', 'Item', width=1.7, excel_width=30),
    column('delivered', 'Delivered', FMT_NUMBER, width=0.8),
    column('returned', 'Returned', FMT_NUMBER, width=0.8),
    column('invoiced', 'Invoiced', FMT_NUMBER, width=0.8),
    column('quantity', 'Not Invoiced', FMT_NUMBER, width=0.8, formula='={delivered}-{returned}-{invoiced}'),
    column('uom_symbol', 'UoM', width=0.5),
    column('unit_price', 'Unit Price', FMT_MONEY, width=0.8),
    column('amount', 'Value', FMT_MONEY, width=1.0, formula='={quantity}*{unit_price}'),
    column('revenue_account', 'Revenue Account', width=1.4, excel_width=28),
]


class DeliveredNotInvoicedReport(BaseSalesReport):

    REPORT_NAME = 'Delivered, Not Invoiced'
    SHEET_TITLE = 'DNI'

    def build(self, params):
        from sales.revenue.utils.accrual_service import delivered_not_invoiced, dni_dict
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        as_of = ctx.as_of(params)
        rows = [dni_dict(r) for r in delivered_not_invoiced(company, as_of, customer)]
        value = sum((r['amount'] for r in rows), ZERO)
        sections = [
            cards_section([
                card('Order Lines', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Customers', fmt_int(len({r['customer_id'] for r in rows})), color='info', fmt='int'),
                card('Unbilled Value', fmt_number(value), color='danger', excel_sum='amount'),
            ]),
            info_section({
                'company': company.company_name,
                'as at': fmt_date(as_of),
                'customer': customer.customer_name if customer else 'All customers',
                'valued at': 'Net order price (after discount, before VAT), base currency',
                'excluded': 'Supplies to own projects (not revenue)',
            }),
            table_section(header='Delivered, not invoiced', columns=COLUMNS, rows=rows,
                          totals={'amount': 'sum'}, empty_text='Everything delivered has been invoiced.'),
        ]
        return {'company': company, 'sub_title': f'As at {fmt_date(as_of or timezone.localdate())}',
                'sections': sections}
