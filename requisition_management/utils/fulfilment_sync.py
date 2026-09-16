"""
Requisition Line Fulfilment Sync
================================
Single owner of every fulfilment axis on a ``RequisitionLineItem``, kept in step with the
documents that drive them:

  * ``ordered_quantity``     / ``order_status``    ← committed Purchase Orders tagged to the line
  * ``received_quantity``    / ``receive_status``  ← approved Goods Receipt Notes for those POs
  * ``issued_quantity``      / ``issue_status``    ← approved Material Issues fulfilling the line
  * ``transferred_quantity`` / ``transfer_status`` ← approved Stock Transfers delivering the line

``MaterialIssueRequisitionService`` and ``StockTransferRequisitionService`` delegate here rather
than mutating the line themselves, so there is exactly one place that decides what a requisition
line's fulfilment is.

Design — recompute, don't delta
--------------------------------
Each call recomputes every axis from the source documents rather than applying incremental
deltas. That makes the operation idempotent and lets a single function serve every trigger
(PO approve / reject / cancel, GRN approve / reverse, material-issue approve / reverse, stock
transfer approve / reverse). It is also what makes the data *self-healing*: a missed event no
longer strands a wrong number forever — the next recompute (or
``manage.py repair_requisition_fulfilment``) restores the truth from the documents.

Because all four quantities are always written together, the model's ``clean()`` invariants
(``ordered ≤ requisition_quantity`` and ``received ≤ ordered``) hold regardless of which document
fired the recompute.

Header roll-up
--------------
``recompute_requisition_header_status`` is the ONLY writer of the APPROVED ↔ RECIEVED roll-up.
Previously the material-issue and stock-transfer services each owned it with contradictory
criteria (``all FULLY_ISSUED`` vs ``all FULLY_TRANSFERRED``) and flipped each other back and
forth. A line now counts as delivered when ``issued + transferred >= requisition_quantity`` —
material can reach the site either by being issued from store stock or by being transferred into
the receiving store, and both count towards the same demand.

Callers are expected to already be inside a ``@transaction.atomic`` block; the
``select_for_update`` below locks each line for the duration of the enclosing transaction.
"""

import logging
from decimal import Decimal

from django.db.models import Q, Sum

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


def resolve_requisition_line_for(line):
    """
    The requisition line a material-issue / stock-transfer line fulfils.

    Prefers the explicit ``requisition_line`` stamp. Falls back to the procurement provenance
    (``purchase_order_line.tagged_requisition_line``) so a line whose stamp is missing — e.g.
    rows written before the stamping fix landed — still resolves to the demand it served.
    Every hop is guarded: the chain is full of nullable links and must degrade to ``None``
    rather than assume a requisition exists. Same guarded-navigation style as
    ``material_issue_boq_service.resolve_boq_line``.
    """
    req_line = getattr(line, 'requisition_line', None)
    if req_line is not None:
        return req_line

    po_line = getattr(line, 'purchase_order_line', None)
    if po_line is not None:
        return getattr(po_line, 'tagged_requisition_line', None)

    return None


def _sum_ordered_quantity(req_line_pk):
    """Σ ordered_quantity across committed PO lines tagged to this requisition line."""
    from procurement.purchase_order.models import PurchaseOrderLineItems

    total = PurchaseOrderLineItems.objects.filter(
        tagged_requisition_line_id=req_line_pk,
        purchase_order__status__in=_ORDERED_PO_STATUSES,
    ).aggregate(total=Sum('ordered_quantity'))['total']
    return total or _ZERO


def _sum_received_quantity(req_line_pk):
    """Σ received_quantity across approved (non-reversed) GRN lines for this requisition line.

    Two receipt paths reach a requisition line:
      * PO receipts — via the GRN line's ``po_line_item.tagged_requisition_line`` provenance;
      * general-items requisition receipts — stamped straight onto ``requisition_line``.
    A general line is never PO'd, so the two sets never overlap for a given line.
    """
    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem

    total = GoodsReceiptNoteLineItem.objects.filter(
        Q(requisition_line_id=req_line_pk)
        | (
            Q(requisition_line__isnull=True)
            & Q(po_line_item__tagged_requisition_line_id=req_line_pk)
        ),
        grn__status='APPROVED',
        grn__is_reversed=False,
    ).aggregate(total=Sum('received_quantity'))['total']
    return total or _ZERO


def _fulfils_requisition_line(req_line_pk):
    """
    The SQL form of ``resolve_requisition_line_for``: a document line serves this requisition
    line if it is stamped with it, OR — when the stamp is absent — its PO provenance traces
    back to it. Keeping both rules in the aggregate is what makes an unstamped historical row
    still count towards the requisition, so the figures are right before the stamp is
    backfilled rather than only after.
    """
    return (
        Q(requisition_line_id=req_line_pk)
        | (
            Q(requisition_line__isnull=True)
            & Q(purchase_order_line__tagged_requisition_line_id=req_line_pk)
        )
    )


def _sum_issued_quantity(req_line_pk):
    """Σ quantity across approved (non-reversed) material-issue lines fulfilling this line."""
    from inventory_management.material_issue.models import MaterialIssueLineItem

    total = MaterialIssueLineItem.objects.filter(
        _fulfils_requisition_line(req_line_pk),
        material_issue__status='APPROVED',
        material_issue__is_reversed=False,
    ).aggregate(total=Sum('quantity'))['total']
    return total or _ZERO


def _sum_transferred_quantity(req_line_pk):
    """Σ quantity across approved (non-reversed) stock-transfer lines delivering this line."""
    from inventory_management.stock_transfer.models import StockTransferLineItem

    total = StockTransferLineItem.objects.filter(
        _fulfils_requisition_line(req_line_pk),
        stock_transfer__status='APPROVED',
        stock_transfer__is_reversed=False,
    ).aggregate(total=Sum('quantity'))['total']
    return total or _ZERO


def recompute_requisition_line_fulfilment(req_line_pk):
    """
    Recompute a single requisition line's four fulfilment quantities from source documents
    and persist. ``save()`` recomputes order / receive / issue / transfer status from the new
    values. Returns the line; a no-op when nothing changed.
    """
    req_line = RequisitionLineItem.objects.select_for_update().get(pk=req_line_pk)

    ordered = _sum_ordered_quantity(req_line_pk)
    received = _sum_received_quantity(req_line_pk)
    issued = _sum_issued_quantity(req_line_pk)
    transferred = _sum_transferred_quantity(req_line_pk)

    unchanged = (
        req_line.ordered_quantity == ordered
        and req_line.received_quantity == received
        and req_line.issued_quantity == issued
        and req_line.transferred_quantity == transferred
    )
    if unchanged:
        return req_line

    req_line.ordered_quantity = ordered
    req_line.received_quantity = received
    req_line.issued_quantity = issued
    req_line.transferred_quantity = transferred
    # save() recomputes all four status fields from the quantities.
    req_line.save()
    logger.info(
        'Requisition line %s fulfilment -> ordered=%s (%s), received=%s (%s), '
        'issued=%s (%s), transferred=%s (%s)',
        req_line_pk,
        ordered, req_line.order_status,
        received, req_line.receive_status,
        issued, req_line.issue_status,
        transferred, req_line.transfer_status,
    )
    return req_line


def recompute_for_lines(req_line_pks):
    """Recompute fulfilment for a collection of requisition line pks (dedup, skip falsy)."""
    for pk in {pk for pk in req_line_pks if pk}:
        recompute_requisition_line_fulfilment(pk)


def projected_fulfilment_errors(extra_received):
    """
    Dry-run the recompute for a set of requisition lines and report the model invariants that
    would break — without writing anything.

    ``extra_received`` maps requisition line pk → quantity a not-yet-approved document would add
    to the received axis (pass ``0`` for a line whose receipt is already counted). The ordered
    axis is read straight from the committed POs, so an over-ordered line is caught here too even
    though the calling document does not touch that axis.

    This exists so a document can surface the breach at SUBMIT time. Without it the first
    failure is ``RequisitionLineItem.clean()`` inside the approval cascade, which rolls the whole
    approval back after the signatory layer has already run — the error then reads as a mystery
    at the last possible moment.
    """
    errors = []
    lines = RequisitionLineItem.objects.select_related('requisition_item').filter(
        pk__in=[pk for pk in extra_received if pk]
    )
    for req_line in lines:
        ordered = _sum_ordered_quantity(req_line.pk)
        received = _sum_received_quantity(req_line.pk) + (extra_received[req_line.pk] or _ZERO)
        item_name = req_line.requisition_item.name if req_line.requisition_item_id else 'item'
        label = f'Requisition line {req_line.line_no} ({item_name})'

        if ordered > req_line.requisition_quantity:
            errors.append(
                f'{label}: ordered quantity ({ordered}) exceeds requisition quantity '
                f'({req_line.requisition_quantity}).'
            )

        # General items are received straight against the requisition (no PO), so their ceiling
        # is the requisition quantity; budgeted items are received against POs. Mirrors
        # RequisitionLineItem.clean().
        if req_line.requisition_item_type == 'GENERAL_ITEMS':
            if received > req_line.requisition_quantity:
                errors.append(
                    f'{label}: total received ({received}) would exceed requisition quantity '
                    f'({req_line.requisition_quantity}).'
                )
        elif received > ordered:
            errors.append(
                f'{label}: total received ({received}) would exceed ordered quantity ({ordered}).'
            )

    return errors


def line_is_delivered(line):
    """
    Whether a requisition line's demand has been met.

    Delivery is the COMBINED store-issue and stock-transfer quantity: material reaches the site
    either by being issued out of store stock or by being transferred into the receiving store,
    and both satisfy the same requisition. Keeping the two quantities on separate axes preserves
    the distinction for reporting (consumption vs delivery) without either one alone having to
    close the requisition.
    """
    delivered = (line.issued_quantity or _ZERO) + (line.transferred_quantity or _ZERO)
    return delivered >= (line.requisition_quantity or _ZERO)


def requisition_fulfilment_status(lines):
    """
    Derived fulfilment progress for a requisition: NOT_STARTED / PARTIALLY_FULFILLED /
    FULLY_FULFILLED. Read-only — separate from ``requisition_status``, which stays the pure
    approval lifecycle.
    """
    lines = list(lines)
    if not lines:
        return 'NOT_STARTED'
    if all(line_is_delivered(l) for l in lines):
        return 'FULLY_FULFILLED'
    any_progress = any(
        ((l.issued_quantity or _ZERO) + (l.transferred_quantity or _ZERO)) > _ZERO
        for l in lines
    )
    return 'PARTIALLY_FULFILLED' if any_progress else 'NOT_STARTED'


def recompute_requisition_header_status(requisition_id, employee=None):
    """
    Roll the requisition to RECIEVED once every line is delivered; revert to APPROVED if a
    reversal re-opens it. Never touches DRAFT / SUBMITTED / REJECTED — those belong to the
    approval workflow.

    This is the single owner of that transition. Both the material-issue and the stock-transfer
    fulfilment services call it, so the two can no longer contradict each other.
    """
    from requisition_management.models import Requisition

    requisition = (
        Requisition.objects.select_for_update()
        .prefetch_related('line_items').get(pk=requisition_id)
    )
    lines = list(requisition.line_items.all())
    if not lines:
        return requisition

    fully_delivered = all(line_is_delivered(l) for l in lines)

    new_status = None
    if fully_delivered and requisition.requisition_status == 'APPROVED':
        new_status = 'RECIEVED'
    elif not fully_delivered and requisition.requisition_status == 'RECIEVED':
        new_status = 'APPROVED'

    if new_status and new_status != requisition.requisition_status:
        update_fields = ['requisition_status', 'last_updated_at']
        requisition.requisition_status = new_status
        if employee is not None:
            requisition.last_updated_by = employee
            update_fields.append('last_updated_by')
        requisition.save(update_fields=update_fields)
        logger.info(
            'Requisition %s status -> %s (fulfilment roll-up)',
            requisition.requisition_no, new_status,
        )
    return requisition
