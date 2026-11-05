"""
Delivered, not invoiced (R-03): goods that left for a customer by ``as_of`` and are not billed by then.

Counted per order line, so goods billed ahead of delivery (invoice policy ON_ORDER) are not counted
twice:  uninvoiced = delivered − returned before billing − invoiced, every figure dated by ``as_of``.
Valued at the order's net unit price (after discounts, before VAT) in base currency. Supplies to the
company's own projects are not revenue and are left out.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q, Sum
from django.utils import timezone

ZERO = Decimal('0')
MILL = Decimal('0.001')


def _sum(qs, field='quantity'):
    return qs.aggregate(t=Sum(field))['t'] or ZERO


def delivered_not_invoiced(company, as_of=None, customer=None):
    from sales.delivery.models import SHIPPED, DeliveryLine
    from sales.sales_invoice.models import InvoiceStatus, SalesInvoiceLine
    from sales.sales_order.models import SalesOrderLine, SalesOrderType
    from sales.sales_return.models import ReturnStatus, SalesReturnLine
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    on = as_of or timezone.localdate()
    shipped = DeliveryLine.objects.filter(
        delivery__company=company, delivery__status__in=SHIPPED, delivery__delivery_date__lte=on).exclude(
        delivery__sales_order__order_type=SalesOrderType.INTERNAL_PROJECT)
    if customer is not None:
        shipped = shipped.filter(delivery__customer=customer)
    order_line_ids = set(shipped.values_list('sales_order_line_id', flat=True))
    accounts = None
    rows = []
    for so_line in (SalesOrderLine.objects.filter(pk__in=order_line_ids)
                    .select_related('sales_order__customer', 'item', 'uom')
                    .order_by('sales_order__customer__customer_name', 'sales_order__order_no', 'line_no')):
        delivered = _sum(shipped.filter(sales_order_line=so_line))
        returned = _sum(SalesReturnLine.objects.filter(
            delivery_line__sales_order_line=so_line, invoice_line__isnull=True,
            sales_return__status=ReturnStatus.RECEIVED, sales_return__return_date__lte=on))
        invoiced = _sum(SalesInvoiceLine.objects.filter(
            Q(sales_order_line=so_line) | Q(delivery_line__sales_order_line=so_line),
            invoice__status=InvoiceStatus.POSTED, invoice__document_date__lte=on).distinct())
        quantity = delivered - returned - invoiced
        if quantity <= ZERO:
            continue
        order = so_line.sales_order
        rate = order.exchange_rate or Decimal('1')
        unit = (so_line.net_amount / so_line.quantity * rate) if so_line.quantity else ZERO
        accounts = accounts or SalesAccounts(company)
        rows.append({
            'sales_order_line': so_line, 'customer': order.customer, 'item': so_line.item,
            'order_no': order.order_no, 'quantity': quantity, 'delivered': delivered, 'invoiced': invoiced,
            'returned': returned, 'uom_symbol': getattr(so_line.uom, 'symbol', ''),
            'unit_price': unit.quantize(Decimal('0.000001'), ROUND_HALF_UP),
            'amount': (quantity * unit).quantize(MILL, ROUND_HALF_UP),
            'revenue_account': accounts.revenue(so_line.item)})
    return rows


def dni_dict(row):
    return {'sales_order_line_id': str(row['sales_order_line'].pk), 'order_no': row['order_no'],
            'customer_id': str(row['customer'].pk), 'customer_name': row['customer'].customer_name,
            'item_name': row['item'].name, 'uom_symbol': row['uom_symbol'], 'delivered': row['delivered'],
            'returned': row['returned'], 'invoiced': row['invoiced'], 'quantity': row['quantity'],
            'unit_price': row['unit_price'], 'amount': row['amount'],
            'revenue_account': f'{row["revenue_account"].code} {row["revenue_account"].name}'}
