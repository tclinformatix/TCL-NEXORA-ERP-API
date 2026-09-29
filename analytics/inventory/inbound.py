"""
What is on its way in: goods ordered and not yet received, what is late, what is
due this week, and the receipts and inspections between the dock and the shelf.

## The open-deliveries report's predicate

Committed purchase-order lines with `received_quantity < ordered_quantity`,
valued with `line_value_expression('pending_quantity')` -- the report's filter
and the procurement tab's valuation, both imported. Line prices are stored in
the order's currency, so the exchange rate is applied exactly as every other
purchase figure applies it.

## Purchase orders have no warehouse

A PO names no receiving store; the receipt does. So the order figures here are
scoped by company only (the manifest declares the warehouse filter dropped for
this widget), while the receipt and inspection counts ARE narrowed to the
caller's warehouses, because a goods receipt has one.

The endpoint is gated on stock analytics AND a purchasing grant: pending order
values are procurement data, and a storekeeper who cannot open a purchase order
is not shown what each supplier owes the company in goods.
"""

from datetime import timedelta

from django.db.models import Count, F, Q

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from inventory_management.quality_control.models import QCInspection, QCInspectionStatus
from procurement.purchase_order.models import PurchaseOrderLineItems
from procurement.reports.base.domain import (
    COMMITTED_PO_STATES, NO_VENDOR, line_value_expression, scope_to_companies,
)

from analytics.core.cache import DOMAIN_INVENTORY, DOMAIN_PROCUREMENT, TTL_TODAY
from analytics.core.provider import AIMetric, register

from .base import TOP_N, InventoryBase, money, qty, total

FEATURE = 'stock-analytics'

#: Either purchasing grant opens the inbound figures -- the endpoint's second,
#: ANDed gate. Not folded into `requires` (a single OR-tuple can't express an
#: AND of two OR-groups), so it is re-checked in `is_permitted()` instead.
PURCHASING_VIEWERS = (('purchase-order', 'view'), ('procurement-reports', 'view'))

#: Receipts waiting on a second person -- inspection or approval.
AWAITING_RECEIPT_STATES = (
    GoodsReceiptNoteStatus.PENDING_INSPECTION,
    GoodsReceiptNoteStatus.INSPECTED,
    GoodsReceiptNoteStatus.PENDING_APPROVAL,
)

DUE_SOON_DAYS = 7


@register
class InboundGoods(InventoryBase):

    key = 'inventory.inbound'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_INVENTORY, DOMAIN_PROCUREMENT)
    cache_ttl = TTL_TODAY

    ai_summary = (
        'Goods on order but not yet fully received -- open value, overdue '
        'and due-soon orders, and which orders are due next -- for the '
        'caller\'s warehouses.'
    )
    ai_metrics = (
        AIMetric('pending_value', unit='currency'),
        AIMetric('overdue_orders', unit='count'),
        AIMetric('overdue_value', unit='currency'),
        AIMetric('due_soon_orders', unit='count'),
        AIMetric('due_soon_value', unit='currency'),
    )
    ai_list_field = 'next_due'

    def is_permitted(self):
        return super().is_permitted() and self.context.has_any(PURCHASING_VIEWERS)

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False})

        today = self.today()
        start, end = self.window()
        soon = today + timedelta(days=DUE_SOON_DAYS)

        lines = (scope_to_companies(PurchaseOrderLineItems.objects.all(), company_ids)
                 .filter(purchase_order__status__in=COMMITTED_PO_STATES,
                         received_quantity__lt=F('ordered_quantity'))
                 .annotate(pending_quantity=F('ordered_quantity') - F('received_quantity')))
        pending = line_value_expression('pending_quantity')
        overdue = Q(purchase_order__expected_delivery_date__lt=today)
        due_soon = Q(purchase_order__expected_delivery_date__gte=today,
                     purchase_order__expected_delivery_date__lte=soon)

        open_lines = lines.aggregate(
            lines=Count('id'),
            orders=Count('purchase_order', distinct=True),
            pending_qty=total('pending_quantity'),
            pending_value=total(pending),
            overdue_orders=Count('purchase_order', distinct=True, filter=overdue),
            overdue_value=total(pending, filter=overdue),
            due_soon_orders=Count('purchase_order', distinct=True, filter=due_soon),
            due_soon_value=total(pending, filter=due_soon),
        )

        return self._envelope({
            'has_scope': True,
            'as_of': today.isoformat(),
            'period': {'from': start.isoformat(), 'to': end.isoformat()},
            'open': {
                'orders': open_lines['orders'],
                'lines': open_lines['lines'],
                'pending_qty': qty(open_lines['pending_qty']),
                'pending_value': money(open_lines['pending_value']),
                'overdue_orders': open_lines['overdue_orders'],
                'overdue_value': money(open_lines['overdue_value']),
                'due_soon_orders': open_lines['due_soon_orders'],
                'due_soon_value': money(open_lines['due_soon_value']),
                'due_soon_days': DUE_SOON_DAYS,
            },
            'by_supplier': self._by_supplier(lines, pending),
            'next_due': self._next_due(lines, pending, today),
            **self._receipts(company_ids, start, end),
            'basis': ('Committed order lines not fully received, valued at the order price in '
                      'base currency. Dated from the order header, which carries one expected '
                      'date for every line.'),
        })

    @staticmethod
    def _by_supplier(lines, pending):
        rows = (lines.values('purchase_order__supplier_id',
                             'purchase_order__supplier__supplier_name')
                .annotate(value=total(pending), orders=Count('purchase_order', distinct=True))
                .order_by('-value')[:TOP_N])
        return [{
            'id': str(row['purchase_order__supplier_id'] or ''),
            'label': row['purchase_order__supplier__supplier_name'] or NO_VENDOR,
            'value': money(row['value']),
            'orders': row['orders'],
        } for row in rows]

    @staticmethod
    def _next_due(lines, pending, today):
        rows = (lines.values('purchase_order_id', 'purchase_order__po_no',
                             'purchase_order__supplier__supplier_name',
                             'purchase_order__expected_delivery_date')
                .annotate(value=total(pending), lines=Count('id'))
                .order_by('purchase_order__expected_delivery_date', 'purchase_order__po_no')[:TOP_N])
        out = []
        for row in rows:
            expected = row['purchase_order__expected_delivery_date']
            out.append({
                'id': str(row['purchase_order_id']),
                'po_no': row['purchase_order__po_no'],
                'supplier': row['purchase_order__supplier__supplier_name'] or NO_VENDOR,
                'expected': expected.isoformat() if expected else None,
                'days': (expected - today).days if expected else None,
                'value': money(row['value']),
                'lines': row['lines'],
            })
        return out

    def _receipts(self, company_ids, start, end):
        receipts = self.narrow(
            scope_to_companies(GoodsReceiptNote.objects.all(), company_ids))
        in_period = Q(status=GoodsReceiptNoteStatus.APPROVED,
                      receive_date__gte=start, receive_date__lte=end)
        grn = receipts.aggregate(
            drafts=Count('id', filter=Q(status=GoodsReceiptNoteStatus.DRAFT)),
            awaiting=Count('id', filter=Q(status__in=AWAITING_RECEIPT_STATES)),
            received=Count('id', filter=in_period),
            received_value=total('grn_value_base', filter=in_period),
        )
        qc = (QCInspection.objects.filter(grn__in=receipts.values('pk'))
              .aggregate(
                  drafts=Count('id', filter=Q(status=QCInspectionStatus.DRAFT)),
                  pending=Count('id', filter=Q(status=QCInspectionStatus.PENDING_APPROVAL))))
        return {
            'receipts': {
                'drafts': grn['drafts'],
                'awaiting': grn['awaiting'],
                'received': grn['received'],
                'received_value': money(grn['received_value']),
            },
            'inspections': {'drafts': qc['drafts'], 'pending': qc['pending']},
        }
