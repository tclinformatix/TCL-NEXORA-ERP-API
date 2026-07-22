"""
Resolve a Material Issue line back to the BOQ budget line its cost belongs to.

The material lifecycle keeps a full provenance chain, so the BOQ line can be recovered
by backtracking existing FKs — no new links are needed:

    MaterialIssueLineItem.purchase_order_line      (set for GRN-sourced issues)
        → PurchaseOrderLineItems.tagged_requisition_line
            → RequisitionLineItem.boq_budgeting_line   → BOQBudgetingLine

    MaterialIssueLineItem.requisition_line         (set for requisition-sourced issues)
        → RequisitionLineItem.boq_budgeting_line   → BOQBudgetingLine

Only ``BUDGETED_BOQ_ITEMS`` requisition lines carry a ``boq_budgeting_line``; general /
directly-purchased / non-budgeted lines have none, so this returns ``None`` and WIP falls
back to the project·cost-center·category grain. Every hop is guarded — the chain is full
of nullable links and must degrade gracefully rather than assume a BOQ exists.

Pure attribute navigation (no imports) so it can be called from the WIP posting service
without creating an import cycle with the material_issue package.
"""


def resolve_boq_line(line):
    """Return the ``BOQBudgetingLine`` a material-issue line rolls up to, or ``None``."""
    # GRN-sourced: the explicit PO-line link reaches the requisition line that carries the
    # budget line. Preferred because a GRN issue always has purchase_order_line set.
    po_line = getattr(line, 'purchase_order_line', None)
    if po_line is not None:
        req_line = getattr(po_line, 'tagged_requisition_line', None)
        if req_line is not None and getattr(req_line, 'boq_budgeting_line_id', None):
            return req_line.boq_budgeting_line

    # Requisition-sourced: the line points straight at its requisition line.
    req_line = getattr(line, 'requisition_line', None)
    if req_line is not None and getattr(req_line, 'boq_budgeting_line_id', None):
        return req_line.boq_budgeting_line

    return None
