"""
Stock Transfer → Requisition Fulfilment Service
===============================================
Reflects an approved (or reversed) stock transfer back onto the demand requisition's
store-transfer fulfilment axis (`transferred_quantity` / `transfer_status`) — the DELIVERY
axis, distinct from the material-issue CONSUMPTION axis (`issued_quantity` / `issue_status`)
and from the procurement order/receive axis.

Fulfilment only — it never touches budget/BOQ/WIP. A transfer delivers material into the
receiving store; actual project consumption + costing still happens at Material Issue, which
keeps its own requisition/BOQ link. Keeping this on a separate axis is what lets both stay
correct (no double counting, no lost budget thread).

The arithmetic lives in `requisition_management.utils.fulfilment_sync`, which recomputes every
axis from the source documents and owns the single APPROVED ↔ RECIEVED header roll-up. This
service only works out WHICH requisition lines a transfer touches. Recompute (rather than the
`+= qty` / `-= qty` this used to do) makes approval and reversal idempotent.

Stateless service, called from inside StockTransferService._execute_transfer_cascade /
.reverse (both already @transaction.atomic) — the same pattern as
MaterialIssueRequisitionService. No request context here (signatory callback), so progress
is logged via `logger`.

  apply_transfer(transfer, employee)    → recompute the fulfilment of every requisition line
                                          this transfer delivers, then roll up the header.
  reverse_transfer(transfer, employee)  → identical; the recompute sees the transfer is no
                                          longer APPROVED/unreversed and drops it back out.
"""

import logging

from requisition_management.utils.fulfilment_sync import (
    recompute_for_lines,
    recompute_requisition_header_status,
    resolve_requisition_line_for,
)

logger = logging.getLogger(__name__)


class StockTransferRequisitionService:
    """Reflects approved/reversed stock-transfer quantities back onto the requisition."""

    def apply_transfer(self, transfer, employee=None):
        """Recompute every requisition line this transfer delivers, then roll up the header."""
        self._sync(transfer, employee)

    def reverse_transfer(self, transfer, employee=None):
        """Symmetric to apply_transfer — recompute is direction-agnostic."""
        self._sync(transfer, employee)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _sync(self, transfer, employee):
        line_pks, requisition_ids = self._touched(transfer)
        if not line_pks:
            return

        recompute_for_lines(line_pks)
        for requisition_id in requisition_ids:
            recompute_requisition_header_status(requisition_id, employee=employee)

        logger.info(
            'Stock Transfer %s synced fulfilment for %s requisition line(s).',
            transfer.transfer_no, len(line_pks),
        )

    def _touched(self, transfer):
        """
        The requisition lines this transfer delivers against, resolved through the explicit
        stamp or — when it is missing — the PO provenance carried by the transfer line.
        """
        line_pks, requisition_ids = set(), set()
        for line in transfer.line_items.select_related(
            'requisition_line', 'purchase_order_line__tagged_requisition_line',
        ).all():
            req_line = resolve_requisition_line_for(line)
            if req_line is None:
                continue
            line_pks.add(req_line.pk)
            requisition_ids.add(req_line.requisition_id)
        return line_pks, requisition_ids
