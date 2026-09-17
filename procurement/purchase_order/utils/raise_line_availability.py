"""
Raised-line availability
========================
How much of each requisition line is still waiting to be put on a purchase order.

A raise (RequisitionRaisedForPO) can be converted to POs piecemeal — a PO for some of its
lines, another PO later for the rest. A line stays available until the quantity on live POs
reaches its requisition quantity. "Live" means every PO except a CANCELLED one: a DRAFT or
REJECTED order still holds its lines (it can be edited and resubmitted), and cancelling it
releases them.

The raise's status is not consulted here; callers decide which statuses may take new POs.
"""

from decimal import Decimal

from django.db.models import DecimalField, Exists, F, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from procurement.purchase_order.models import PurchaseOrderLineItems, PurchaseOrderStatusChoices
from requisition_management.models import RequisitionLineItem

_ZERO = Decimal('0')

# PO statuses whose lines do not hold requisition quantity.
RELEASED_PO_STATUSES = (PurchaseOrderStatusChoices.CANCELLED,)


def _live_po_lines():
    return PurchaseOrderLineItems.objects.exclude(purchase_order__status__in=RELEASED_PO_STATUSES)


def po_quantity_by_line(line_ids, exclude_po=None):
    """{requisition line pk: Σ ordered quantity on live POs}. Lines with none are absent."""
    qs = _live_po_lines().filter(tagged_requisition_line_id__in=list(line_ids))
    if exclude_po is not None:
        qs = qs.exclude(purchase_order=exclude_po)
    return {
        row['tagged_requisition_line_id']: row['total'] or _ZERO
        for row in qs.values('tagged_requisition_line_id').annotate(total=Sum('ordered_quantity'))
    }


def with_remaining_po_quantity(line_qs):
    """Annotate a RequisitionLineItem queryset with ``remaining_po_quantity``."""
    on_po = (
        _live_po_lines()
        .filter(tagged_requisition_line=OuterRef('pk'))
        .order_by()
        .values('tagged_requisition_line')
        .annotate(total=Sum('ordered_quantity'))
        .values('total')[:1]
    )
    decimal = DecimalField(max_digits=18, decimal_places=3)
    return line_qs.annotate(
        po_quantity=Coalesce(Subquery(on_po, output_field=decimal), Value(_ZERO), output_field=decimal),
    ).annotate(
        remaining_po_quantity=F('requisition_quantity') - F('po_quantity'),
    )


def open_lines(line_qs):
    """The lines of ``line_qs`` that still have quantity left to put on a PO."""
    return with_remaining_po_quantity(line_qs).filter(requisition_quantity__gt=F('po_quantity'))


def raises_with_open_lines(raise_qs):
    """Raises that still have at least one line with quantity left to put on a PO."""
    lines = open_lines(RequisitionLineItem.objects.filter(purchase_orders=OuterRef('pk')))
    return raise_qs.filter(Exists(lines))
