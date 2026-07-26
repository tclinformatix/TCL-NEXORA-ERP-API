"""
Material Issue → Requisition Fulfilment Service
===============================================
Reflects an approved (or reversed) material issue back onto the source requisition's
store-issue fulfilment axis (`issued_quantity` / `issue_status`) — the *consumption* axis,
distinct from the procurement order/receive axis and from the stock-transfer delivery axis.

The arithmetic itself lives in `requisition_management.utils.fulfilment_sync`, which
recomputes every axis from the source documents. This service's only job is to work out
WHICH requisition lines this issue touches and hand them over. Recompute (rather than the
`+= qty` / `-= qty` this used to do) makes approval and reversal idempotent and lets a
missed event heal on the next recompute instead of stranding a wrong number forever.

Stateless service, called from inside MaterialIssueService._execute_issue_cascade /
.reverse (both already @transaction.atomic) — the same pattern as
MaterialIssueStockService. No request context here (signatory callback), so progress
is logged via `logger`, consistent with the rest of the cascade.

  apply_issue(issue, employee)    → recompute the fulfilment of every requisition line this
                                    issue serves, then roll up the requisition header.
  reverse_issue(issue, employee)  → identical; the recompute sees the issue is no longer
                                    APPROVED/unreversed and drops its quantity back out.
"""

import logging

from requisition_management.utils.fulfilment_sync import (
    recompute_for_lines,
    recompute_requisition_header_status,
    resolve_requisition_line_for,
)

logger = logging.getLogger(__name__)


class MaterialIssueRequisitionService:
    """Reflects approved/reversed material-issue quantities back onto the requisition."""

    def apply_issue(self, issue, employee=None):
        """Recompute every requisition line this issue fulfils, then roll up the header."""
        self._sync(issue, employee)

    def reverse_issue(self, issue, employee=None):
        """Symmetric to apply_issue — recompute is direction-agnostic."""
        self._sync(issue, employee)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _sync(self, issue, employee):
        line_pks, requisition_ids = self._touched(issue)
        if not line_pks:
            return

        recompute_for_lines(line_pks)
        for requisition_id in requisition_ids:
            recompute_requisition_header_status(requisition_id, employee=employee)

        logger.info(
            'Material Issue %s synced fulfilment for %s requisition line(s).',
            issue.issue_no, len(line_pks),
        )

    def _touched(self, issue):
        """
        The requisition lines this issue serves, resolved through the explicit stamp or —
        when it is missing — the PO provenance the GRN-sourced line already carries.
        """
        line_pks, requisition_ids = set(), set()
        for line in issue.line_items.select_related(
            'requisition_line', 'purchase_order_line__tagged_requisition_line',
        ).all():
            req_line = resolve_requisition_line_for(line)
            if req_line is None:
                continue
            line_pks.add(req_line.pk)
            requisition_ids.add(req_line.requisition_id)
        return line_pks, requisition_ids
