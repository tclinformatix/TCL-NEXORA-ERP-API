"""
Delivery Register — every delivery (truck ticket) in the period, one row per delivery line: order,
customer, warehouse, vehicle / ticket / driver, quantity, cost of goods issued, and how much has
been invoiced or returned.

Draft deliveries are left out unless a status is chosen; cancelled and reversed ones show with
their status so the register explains every number that was ever issued.
"""
from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('delivery_no', 'Delivery No', width=1.1, excel_width=20),
    column('order_no', 'Order No', width=1.0, excel_width=20),
    column('customer_name', 'Customer', width=1.5, excel_width=28),
    column('warehouse', 'Warehouse', width=1.1, excel_width=20),
    column('vehicle', 'Vehicle / Ticket', width=1.1, excel_width=22),
    column('status', 'Status', width=0.7, excel_width=12),
    column('item_name', 'Item', width=1.4, excel_width=28),
    column('quantity', 'Qty', FMT_NUMBER, width=0.7),
    column('uom', 'UoM', width=0.5),
    column('invoiced', 'Invoiced', FMT_NUMBER, width=0.7),
    column('returned', 'Returned', FMT_NUMBER, width=0.7),
    column('cost', 'Cost of Goods', FMT_MONEY, width=0.9),
]


def delivery_rows(company, date_from, date_to, customer=None, warehouse=None, status=None):
    from sales.delivery.models import DeliveryLine, DeliveryStatus
    from sales.sales_order.models import SalesOrderType
    qs = (DeliveryLine.objects.filter(delivery__company=company, delivery__delivery_date__gte=date_from,
                                      delivery__delivery_date__lte=date_to)
          .select_related('delivery__customer', 'delivery__sales_order', 'delivery__warehouse', 'item', 'uom'))
    qs = qs.filter(delivery__status=status) if status else qs.exclude(delivery__status=DeliveryStatus.DRAFT)
    if customer is not None:
        qs = qs.filter(delivery__customer=customer)
    if warehouse is not None:
        qs = qs.filter(delivery__warehouse=warehouse)
    rows = []
    for line in qs.order_by('delivery__delivery_date', 'delivery__delivery_no', 'line_no'):
        d = line.delivery
        rows.append({
            'delivery_id': str(d.pk), 'date': d.delivery_date, 'delivery_no': d.delivery_no,
            'order_no': d.sales_order.order_no, 'customer_name': d.customer.customer_name,
            'warehouse': d.warehouse.name, 'status': d.get_status_display(), 'status_code': d.status,
            'vehicle': ' / '.join(p for p in (d.vehicle_no, d.ticket_no) if p),
            'item_name': line.item.name, 'quantity': line.quantity, 'uom': getattr(line.uom, 'symbol', '') or '',
            'invoiced': line.invoiced_quantity, 'returned': line.returned_quantity, 'cost': line.total_cost,
            # internal-project supply moves at cost and is never invoiced (same rule as delivered-not-invoiced)
            'billable': d.sales_order.order_type != SalesOrderType.INTERNAL_PROJECT,
        })
    return rows


class DeliveryRegisterReport(BaseSalesReport):

    REPORT_NAME = 'Delivery Register'
    SHEET_TITLE = 'Deliveries'

    def build(self, params):
        from sales.delivery.models import SHIPPED, DeliveryStatus
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        warehouse = ctx.resolve_warehouse(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        status = ctx.choice_param(params, 'delivery_status', DeliveryStatus.values)
        rows = delivery_rows(company, date_from, date_to, customer, warehouse, status)
        shipped = [r for r in rows if r['status_code'] in SHIPPED]
        sections = [
            cards_section([
                card('Deliveries', fmt_int(len({r['delivery_id'] for r in shipped})), color='primary', fmt='int'),
                card('Lines', fmt_int(len(shipped)), color='info', fmt='int'),
                card('Cost of Goods Issued', fmt_number(sum((r['cost'] for r in shipped), ZERO)), color='warning'),
                card('Awaiting Invoice (lines)',
                     fmt_int(sum(1 for r in shipped if r['billable'] and r['invoiced'] + r['returned'] < r['quantity'])),
                     color='danger', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'customer': customer.customer_name if customer else 'All customers',
                'warehouse': warehouse.name if warehouse else 'All warehouses',
            }),
            table_section(header='Deliveries', columns=COLUMNS, rows=rows, totals={'cost': 'sum'},
                          empty_text='No deliveries in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
