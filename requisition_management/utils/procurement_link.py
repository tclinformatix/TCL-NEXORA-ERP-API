"""
Procurement traceability — "what was ordered against this requisition?"

The reverse of `PODetailSerializer.requisition_detail`, which answers the same question from
the PO's side. Feeds the Purchase Orders panel on the Requisition detail page.

Permission note
---------------
Plain ORM queries, deliberately NOT an HTTP call into the purchase-order API. The requisition
module exposes its own endpoint over these functions gated by `requisition-list:view`, so a user
who can see a requisition can see what was ordered for it without also needing `purchase-order`
grants — the same arrangement as `material_issue_consumption_query`.

`PurchaseOrderLineItems.tagged_requisition_line` is the authoritative link. The denormalised
`Requisition.purchase_order_no` header field is not used: it is written only on some creation
paths and is routinely NULL even for requisitions that demonstrably have a PO.
"""

from decimal import Decimal

_ZERO = Decimal('0')

# PO statuses under which a line's quantity genuinely counts as ordered. Kept identical to
# fulfilment_sync._ORDERED_PO_STATUSES so the panel and the requisition line's
# `ordered_quantity` can never disagree about which POs are committed.
from requisition_management.utils.fulfilment_sync import _ORDERED_PO_STATUSES


def purchase_orders_for_requisition(requisition):
    """
    Purchase orders raised against this requisition, the per-line procurement progress, and
    the raise-for-PO records that started the chain.

    In-flight POs (DRAFT / PENDING_APPROVAL) are included so a requisition shows a PO the
    moment it is raised, flagged `counts_towards_fulfilment=False` — only committed POs move
    the requisition line's `ordered_quantity`.
    """
    from procurement.purchase_order.models import (
        PurchaseOrderLineItems, RequisitionRaisedForPO,
    )

    po_lines = (
        PurchaseOrderLineItems.objects
        .filter(tagged_requisition_line__requisition=requisition)
        .select_related(
            'purchase_order__supplier',
            'purchase_order__purchase_currency',
            'tagged_requisition_line__requisition_item',
            'item',
        )
        .order_by('purchase_order__po_no', 'line_no')
    )

    by_po = {}
    for pl in po_lines:
        po = pl.purchase_order
        req_line = pl.tagged_requisition_line
        entry = by_po.get(po.pk)
        if entry is None:
            entry = by_po[po.pk] = {
                'purchase_order_id': str(po.pk),
                'po_no': po.po_no,
                'status': po.status,
                'status_display': po.get_status_display(),
                'created_at': po.created_at,
                'expected_delivery_date': po.expected_delivery_date,
                'supplier_name': getattr(po.supplier, 'supplier_name', None),
                'currency_code': getattr(po.purchase_currency, 'code', None),
                'counts_towards_fulfilment': po.status in _ORDERED_PO_STATUSES,
                'ordered_value': _ZERO,
                'lines': [],
            }
        line_total = (pl.ordered_quantity or _ZERO) * (pl.unit_price or _ZERO)
        entry['ordered_value'] += line_total
        entry['lines'].append({
            'po_line_no': pl.line_no,
            'requisition_line_no': req_line.line_no,
            'item_name': getattr(pl.item, 'name', None),
            'item_sku': getattr(pl.item, 'sku', None),
            'ordered_quantity': pl.ordered_quantity,
            'unit_price': pl.unit_price,
            'line_total': line_total,
        })

    purchase_orders = list(by_po.values())

    line_procurement = [{
        'line_no': l.line_no,
        'item_name': getattr(l.requisition_item, 'name', None),
        'item_sku': getattr(l.requisition_item, 'sku', None),
        'requisition_quantity': l.requisition_quantity,
        'ordered_quantity': l.ordered_quantity,
        'pending_order_quantity': l.get_pending_quantity(),
        'order_status': l.order_status,
        'order_status_display': l.get_order_status_display(),
        'received_quantity': l.received_quantity,
        'pending_receive_quantity': l.get_pending_receive_quantity(),
        'receive_status': l.receive_status,
        'receive_status_display': l.get_receive_status_display(),
    } for l in requisition.line_items.select_related('requisition_item').order_by('line_no')]

    raised = [{
        'id': str(r.pk),
        'status': r.status,
        'status_display': r.get_status_display(),
        'created_at': r.created_at,
        'line_item_count': r.requisition_line_items.count(),
    } for r in (
        RequisitionRaisedForPO.objects
        .filter(requisition_no=requisition)
        .prefetch_related('requisition_line_items')
        .order_by('-created_at')
    )]

    counted = [p for p in purchase_orders if p['counts_towards_fulfilment']]
    return {
        'purchase_orders': purchase_orders,
        'line_procurement': line_procurement,
        'raised_for_po': raised,
        'totals': {
            'po_count': len(purchase_orders),
            'counted_po_count': len(counted),
            'ordered_value': sum(p['ordered_value'] for p in counted),
        },
    }


def purchase_order_nos_for_requisition(requisition):
    """
    The PO numbers raised against this requisition, derived from the line tags.

    Used by the requisition serializers in place of the stale denormalised
    `Requisition.purchase_order_no` char field.
    """
    from procurement.purchase_order.models import PurchaseOrderLineItems

    return list(
        PurchaseOrderLineItems.objects
        .filter(tagged_requisition_line__requisition=requisition)
        .values_list('purchase_order__po_no', flat=True)
        .distinct()
        .order_by('purchase_order__po_no')
    )
