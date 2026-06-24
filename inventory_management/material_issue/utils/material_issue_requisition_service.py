"""
Material Issue → Requisition Fulfilment Service
===============================================
Updates the store-issue fulfilment axis on the source requisition when a material
issue is approved (and undoes it on reversal). This is the *consumption* axis
(`issued_quantity` / `issue_status`), distinct from the procurement order/receive
axis (`ordered_quantity` / `received_quantity`).

Stateless service, called from inside MaterialIssueService._execute_issue_cascade /
.reverse (both already @transaction.atomic) — the same pattern as
MaterialIssueStockService. No request context here (signatory callback), so progress
is logged via `logger`, consistent with the rest of the cascade.

  apply_issue(issue, employee)    → per line with a requisition_line: accumulate
                                     issued_quantity, recompute issue_status, then
                                     roll the parent requisition to RECIEVED when
                                     every line is fully issued.
  reverse_issue(issue, employee)  → symmetric decrement + roll-back.
"""

import logging
from decimal import Decimal

from requisition_management.models import RequisitionLineItem

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class MaterialIssueRequisitionService:
    """Reflects approved/reversed material-issue quantities back onto the requisition."""

    def apply_issue(self, issue, employee=None):
        """Add each fulfilled line's quantity onto its requisition line and roll up status."""
        touched_requisitions = set()
        for line in issue.line_items.select_related('requisition_line').all():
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

    def reverse_issue(self, issue, employee=None):
        """Subtract each fulfilled line's quantity back off its requisition line."""
        touched_requisitions = set()
        for line in issue.line_items.select_related('requisition_line').all():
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
        """Lock the requisition line, apply the delta, and let save() recompute issue_status."""
        req_line = (
            RequisitionLineItem.objects.select_for_update().get(pk=req_line_pk)
        )
        new_issued = (req_line.issued_quantity or _ZERO) + delta
        if new_issued < _ZERO:
            new_issued = _ZERO
        req_line.issued_quantity = new_issued
        # save() recomputes issue_status (and order/receive status) from the quantities.
        req_line.save()
        logger.info(
            'Requisition line %s issued_quantity -> %s (%s)',
            req_line_pk, new_issued, req_line.issue_status,
        )

    def _recompute_requisition_status(self, requisition_id, employee):
        """
        Roll the requisition to RECIEVED once every line is fully issued; revert to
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

        fully_issued = all(l.issue_status == 'FULLY_ISSUED' for l in lines)

        new_status = None
        if fully_issued and requisition.requisition_status == 'APPROVED':
            new_status = 'RECIEVED'
        elif not fully_issued and requisition.requisition_status == 'RECIEVED':
            new_status = 'APPROVED'

        if new_status and new_status != requisition.requisition_status:
            update_fields = ['requisition_status', 'last_updated_at']
            requisition.requisition_status = new_status
            if employee is not None:
                requisition.last_updated_by = employee
                update_fields.append('last_updated_by')
            requisition.save(update_fields=update_fields)
            logger.info(
                'Requisition %s status -> %s (store-issue fulfilment)',
                requisition.requisition_no, new_status,
            )
