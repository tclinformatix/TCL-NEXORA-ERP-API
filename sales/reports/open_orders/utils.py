"""
Open Orders & Backlog — every approved sales order line with something still to deliver.

Open quantity is the order line's own rule (``SalesOrderLine.open_quantity``: ordered − delivered −
closed short). Valued at the line's net unit price (after discounts, before VAT) in base currency.
Lines past their requested date are counted as late. Blanket orders are frameworks, not demand —
their call-offs are the orders — so they are left out; supplies to own projects are kept (they
still have to leave the warehouse).
"""
from decimal import Decimal

from django.utils import timezone

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, BaseSalesReport, ZERO,
    breakdown_section, card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.documents import _m

COLUMNS = [
    column('order_no', 'Order No', width=1.1, excel_width=20),
    column('order_date', 'Order Date', FMT_DATE, width=0.8),
    column('customer_name', 'Customer', width=1.6, excel_width=30),
    column('order_type', 'Type', width=0.8, excel_width=14),
    column('item_name', 'Item', width=1.6, excel_width=30),
    column('ordered', 'Ordered', FMT_NUMBER, width=0.8),
    column('delivered', 'Delivered', FMT_NUMBER, width=0.8),
    column('open_qty', 'Open Qty', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('requested_date', 'Requested', FMT_DATE, width=0.8),
    column('days_late', 'Days Late', FMT_INT, width=0.6),
    column('open_value', 'Open Value', FMT_MONEY, width=1.0),
]


def backlog_rows(company, customer=None, salesperson=None, warehouse=None, as_of=None):
    from django.db.models import Q
    from sales.sales_order.models import OPEN, SalesOrderLine, SalesOrderType
    today = as_of or timezone.localdate()
    qs = (SalesOrderLine.objects.filter(sales_order__company=company, sales_order__status__in=OPEN)
          .exclude(sales_order__order_type=SalesOrderType.BLANKET)
          .select_related('sales_order__customer', 'item', 'uom'))
    if customer is not None:
        qs = qs.filter(sales_order__customer=customer)
    if salesperson is not None:
        qs = qs.filter(Q(sales_order__salesperson=salesperson)
                       | Q(sales_order__salesperson__isnull=True, sales_order__customer__salesperson=salesperson))
    if warehouse is not None:
        qs = qs.filter(Q(warehouse=warehouse) | Q(warehouse__isnull=True, sales_order__warehouse=warehouse))
    rows = []
    for line in qs.order_by('sales_order__document_date', 'sales_order__order_no', 'line_no'):
        open_qty = line.open_quantity
        if open_qty <= ZERO:
            continue
        order = line.sales_order
        rate = order.exchange_rate or Decimal('1')
        unit = (line.net_amount / line.quantity) if line.quantity else ZERO
        wanted = line.requested_date or order.requested_date
        rows.append({
            'order_id': str(order.pk), 'order_no': order.order_no, 'order_date': order.document_date,
            'customer_name': order.customer.customer_name, 'order_type': order.get_order_type_display(),
            'status': order.get_status_display(), 'item_name': line.item.name,
            'ordered': line.quantity, 'delivered': line.delivered_quantity, 'open_qty': open_qty,
            'uom': getattr(line.uom, 'symbol', '') or '', 'requested_date': wanted,
            'days_late': max(0, (today - wanted).days) if wanted else 0,
            'open_value': _m(open_qty * unit * rate),
        })
    return rows


class OpenOrdersReport(BaseSalesReport):

    REPORT_NAME = 'Open Orders & Backlog'
    SHEET_TITLE = 'Backlog'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        salesperson = ctx.resolve_salesperson(params, company)
        warehouse = ctx.resolve_warehouse(params, company)
        rows = backlog_rows(company, customer, salesperson, warehouse)

        value = sum((r['open_value'] for r in rows), ZERO)
        late = [r for r in rows if r['days_late'] > 0]
        by_customer = {}
        for row in rows:
            group = by_customer.setdefault(row['customer_name'], {
                'customer_name': row['customer_name'], 'orders': set(), 'open_value': ZERO, 'late_value': ZERO})
            group['orders'].add(row['order_id'])
            group['open_value'] += row['open_value']
            if row['days_late'] > 0:
                group['late_value'] += row['open_value']
        summary = sorted(({**g, 'orders': len(g['orders'])} for g in by_customer.values()),
                         key=lambda g: -g['open_value'])
        sections = [
            cards_section([
                card('Open Orders', fmt_int(len({r['order_id'] for r in rows})), color='primary', fmt='int'),
                card('Open Lines', fmt_int(len(rows)), color='info', fmt='int'),
                card('Backlog Value', fmt_number(value), color='success', excel_sum='open_value'),
                card('Late Value', fmt_number(sum((r['open_value'] for r in late), ZERO)), color='danger'),
            ]),
            info_section({
                'company': company.company_name,
                'as at': fmt_date(timezone.localdate()),
                'customer': customer.customer_name if customer else 'All customers',
                'valued at': 'Net order price (after discount, before VAT), base currency',
            }),
            breakdown_section(
                header='Backlog by customer', rows=summary,
                columns=[column('customer_name', 'Customer', width=2.0), column('orders', 'Orders', 'int', width=0.6),
                         column('open_value', 'Open Value', FMT_MONEY), column('late_value', 'Late', FMT_MONEY)],
                share_column='open_value', empty_text='Nothing left to deliver.'),
            table_section(header='Open lines', columns=COLUMNS, rows=rows, totals={'open_value': 'sum'},
                          empty_text='Nothing left to deliver.'),
        ]
        return {'company': company, 'sub_title': f'As at {fmt_date(timezone.localdate())}', 'sections': sections}
