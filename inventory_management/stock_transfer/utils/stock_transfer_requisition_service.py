"""
Stock Transfer → Requisition Fulfilment Service
===============================================
Updates the store-transfer (inter-warehouse delivery) fulfilment axis on the demand
requisition when a stock transfer is approved (and undoes it on reversal). This is the
DELIVERY axis (`transferred_quantity` / `transfer_status`), distinct from the material-issue
CONSUMPTION axis (`issued_quantity` / `issue_status`) and from the procurement order/receive
axis.

Fulfilment only — it never touches budget/BOQ/WIP. A transfer delivers material into the
receiving store; actual project consumption + costing still happens at Material Issue, which
keeps its own requisition/BOQ link. Keeping this on a separate axis is what lets both stay
correct (no double counting, no lost budget thread).

Stateless service, called from inside StockTransferService._execute_transfer_cascade /
.reverse (both already @transaction.atomic) — the same pattern as
MaterialIssueRequisitionService. No request context here (signatory callback), so progress
is logged via `logger`.

  apply_transfer(transfer, employee)    → per line with a requisition_line: accumulate
                                           transferred_quantity, recompute transfer_status,
                                           then roll the requisition to RECIEVED when every
                                           line is fully transferred.
  reverse_transfer(transfer, employee)  → symmetric decrement + roll-back.
"""

import logging
from decimal import Decimal

from requisition_management.models import RequisitionLineItem

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class StockTransferRequisitionService:
    """Reflects approved/reversed stock-transfer quantities back onto the requisition."""

    def apply_transfer(self, transfer, employee=None):
        """Add each delivered line's quantity onto its requisition line and roll up status."""
        touched_requisitions = set()
        for line in transfer.line_items.select_related('requisition_line').all():
            req_line = line.requisition_line
            if req_line is None:
                continue
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue
            self._adjust_line(req_line.pk, qty)
            touched_requisitions.add(req_line.requisition_id)

        for requisition_id in touched_requisitions:
            self._recompute_requisition_status(requisition_id, employee)

    def reverse_transfer(self, transfer, employee=None):
        """Subtract each delivered line's quantity back off its requisition line."""
        touched_requisitions = set()
        for line in transfer.line_items.select_related('requisition_line').all():
            req_line = line.requisition_line
            if req_line is None:
                continue
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue
            self._adjust_line(req_line.pk, -qty)
            touched_requisitions.add(req_line.requisition_id)

        for requisition_id in touched_requisitions:
            self._recompute_requisition_status(requisition_id, employee)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _adjust_line(self, req_line_pk, delta):
        """Lock the requisition line, apply the delta, and let save() recompute transfer_status."""
        req_line = (
            RequisitionLineItem.objects.select_for_update().get(pk=req_line_pk)
        )
        new_transferred = (req_line.transferred_quantity or _ZERO) + delta
        if new_transferred < _ZERO:
            new_transferred = _ZERO
        req_line.transferred_quantity = new_transferred
        # save() recomputes transfer_status (and the other axes) from the quantities.
        req_line.save()
        logger.info(
            'Requisition line %s transferred_quantity -> %s (%s)',
            req_line_pk, new_transferred, req_line.transfer_status,
        )

    def _recompute_requisition_status(self, requisition_id, employee):
        """
        Roll the requisition to RECIEVED once every line is fully transferred; revert to
        APPROVED if a reversal re-opens it. Never touches DRAFT/SUBMITTED/REJECTED.
        """
        from requisition_management.models import Requisition

        requisition = (
            Requisition.objects.select_for_update()
            .prefetch_related('line_items').get(pk=requisition_id)
        )
        lines = list(requisition.line_items.all())
        if not lines:
            return

        fully_transferred = all(l.transfer_status == 'FULLY_TRANSFERRED' for l in lines)

        new_status = None
        if fully_transferred and requisition.requisition_status == 'APPROVED':
            new_status = 'RECIEVED'
        elif not fully_transferred and requisition.requisition_status == 'RECIEVED':
            new_status = 'APPROVED'

        if new_status and new_status != requisition.requisition_status:
            update_fields = ['requisition_status', 'last_updated_at']
            requisition.requisition_status = new_status
            if employee is not None:
                requisition.last_updated_by = employee
                update_fields.append('last_updated_by')
            requisition.save(update_fields=update_fields)
            logger.info(
                'Requisition %s status -> %s (store-transfer fulfilment)',
                requisition.requisition_no, new_status,
            )
