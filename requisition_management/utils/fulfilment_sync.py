"""
Requisition Line Fulfilment Sync
================================
Keeps the procurement fulfilment axes on a ``RequisitionLineItem`` in step with the
documents that drive them:

  * ``ordered_quantity`` / ``order_status``   ← committed Purchase Orders tagged to the line
  * ``received_quantity`` / ``receive_status`` ← approved Goods Receipt Notes for those POs

This is the procurement counterpart to ``MaterialIssueRequisitionService`` (which owns the
store-issue axis ``issued_quantity`` / ``issue_status``). Both follow the same contract:
mutate the requisition line's quantity fields, then call ``save()`` so the model recomputes
its own status fields from the quantities.

Design — recompute, don't delta
--------------------------------
Each call recomputes both axes from the source documents rather than applying incremental
deltas. That makes the operation idempotent and lets a single function serve every trigger
(PO approve / reject / cancel, GRN approve / reverse). Because ``ordered_quantity`` and
``received_quantity`` are always recomputed together, the model's ``clean()`` invariants
(``ordered ≤ requisition_quantity`` and ``received ≤ ordered``) hold regardless of which
document fired the recompute.

The requisition *header* status is intentionally NOT touched here — the RECIEVED roll-up is
owned by the store-issue axis (``MaterialIssueRequisitionService``) to avoid two writers
fighting over the same field.

Callers are expected to already be inside a ``@transaction.atomic`` block; the
``select_for_update`` below locks each line for the duration of the enclosing transaction.
"""

import logging
from decimal import Decimal

from django.db.models import Sum

from requisition_management.models import RequisitionLineItem

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

# PO statuses under which a line's quantity counts as "ordered" against its requisition line.
# This mirrors the committed-quantity concept in purchase_order_utils._COMMITTED_PO_STATUSES
# but excludes PENDING_APPROVAL: a line is only genuinely "ordered" once the PO is approved.
_ORDERED_PO_STATUSES = (
    'APPROVED',
    'SENT_TO_VENDOR',
    'PARTIALLY_RECEIVED',
    'FULLY_RECEIVED',
    'PARTIALLY_BILLED',
    'FULLY_BILLED',
    'CLOSED',
)


def _sum_ordered_quantity(req_line_pk):
    """Σ ordered_quantity across committed PO lines tagged to this requisition line."""
    from procurement.purchase_order.models import PurchaseOrderLineItems

    total = PurchaseOrderLineItems.objects.filter(
        tagged_requisition_line_id=req_line_pk,
        purchase_order__status__in=_ORDERED_PO_STATUSES,
    ).aggregate(total=Sum('ordered_quantity'))['total']
    return total or _ZERO


def _sum_received_quantity(req_line_pk):
    """Σ received_quantity across approved (non-reversed) GRN lines for this requisition line."""
    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem

    total = GoodsReceiptNoteLineItem.objects.filter(
        po_line_item__tagged_requisition_line_id=req_line_pk,
        grn__status='APPROVED',
        grn__is_reversed=False,
    ).aggregate(total=Sum('received_quantity'))['total']
    return total or _ZERO


def recompute_requisition_line_fulfilment(req_line_pk):
    """
    Recompute a single requisition line's ordered/received quantities from source documents
    and persist. ``save()`` recomputes order_status / receive_status from the new values.
    """
    req_line = RequisitionLineItem.objects.select_for_update().get(pk=req_line_pk)

    ordered = _sum_ordered_quantity(req_line_pk)
    received = _sum_received_quantity(req_line_pk)

    if req_line.ordered_quantity == ordered and req_line.received_quantity == received:
        return req_line

    req_line.ordered_quantity = ordered
    req_line.received_quantity = received
    # save() recomputes order_status / receive_status (and issue_status) from the quantities.
    req_line.save()
    logger.info(
        'Requisition line %s fulfilment -> ordered=%s (%s), received=%s (%s)',
        req_line_pk, ordered, req_line.order_status, received, req_line.receive_status,
    )
    return req_line


def recompute_for_lines(req_line_pks):
    """Recompute fulfilment for a collection of requisition line pks (dedup, skip falsy)."""
    for pk in {pk for pk in req_line_pks if pk}:
        recompute_requisition_line_fulfilment(pk)
