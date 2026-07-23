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


def resolve_consumption_treatment(issue, line):
    """
    The GL treatment a consumption line takes — the three-way split that decides which debit
    account the material-issue voucher hits:

        'COGS'         non-project consumption → expensed directly to COGS.
        'WIP'          project-tagged consumption of a BUDGETED (BOQ) item → capitalize to WIP
                       (Dr WIP), relieved to COGS later on revenue recognition. Also the default
                       for project-tagged consumption whose budget membership is unknown
                       (free-form issues) — preserving the prior WIP-capitalization behavior.
        'DIRECT_COST'  project-tagged consumption of a NON-budget (GENERAL) requisition item →
                       expensed straight to the project (Dr Direct Cost), project tagged as
                       sub-ledger party. This is what makes non-budget project consumption
                       trackable.

    "Non-budget" is identified authoritatively by a GENERAL_ITEMS requisition line — the exact
    population the requirement targets (general items received from a requisition, then
    consumed). Budgeted consumption (resolves to a BOQ line) stays WIP; free-form project
    consumption (no requisition line, budget membership unknown) also stays WIP, unchanged.

    Pure attribute navigation so it can be shared by the WIP posting service without an import
    cycle. ``requisition_line`` is resolved via the shared provenance rule so GRN-sourced issues
    (which stamp requisition_line) are classified the same as requisition-sourced ones.
    """
    if not getattr(issue, 'project_id', None):
        return 'COGS'
    # Budgeted BOQ consumption capitalizes to WIP.
    if resolve_boq_line(line) is not None:
        return 'WIP'
    # A general (non-budget) requisition line expenses straight to the project as direct cost.
    req_line = _resolve_requisition_line(line)
    if req_line is not None and getattr(req_line, 'requisition_item_type', None) == 'GENERAL_ITEMS':
        return 'DIRECT_COST'
    # Free-form project issue (no explicit requisition link): the consumed item may still be a
    # general (non-budget) requisition item for this project — general items are now issued
    # free-form rather than from the requisition, so keep the Direct-Cost tracking for them.
    if req_line is None and _matches_open_general_requisition(issue, line):
        return 'DIRECT_COST'
    # Project-tagged but budget membership unknown (free-form) → preserve prior WIP behavior.
    return 'WIP'


# Requisition statuses whose lines are still "open" for consumption.
_OPEN_REQUISITION_STATUSES = ('APPROVED', 'RECIEVED')


def _matches_open_general_requisition(issue, line):
    """True when a free-form issue line's item is an OPEN general (non-budget) requisition item
    for the issue's project — the signal that keeps free-form general consumption on Direct Cost.

    "Open" = an APPROVED/RECIEVED requisition of the same project carries a GENERAL_ITEMS line
    for this item with pending-issue quantity remaining. Lazy import keeps this module free of a
    top-level requisition dependency (it is imported by the WIP posting service)."""
    project_id = getattr(issue, 'project_id', None)
    item_id = getattr(line, 'item_id', None)
    if not project_id or not item_id:
        return False
    from django.db.models import F
    from requisition_management.models import RequisitionLineItem
    return RequisitionLineItem.objects.filter(
        requisition__project_id=project_id,
        requisition__requisition_status__in=_OPEN_REQUISITION_STATUSES,
        requisition_item_type='GENERAL_ITEMS',
        requisition_item_id=item_id,
        requisition_quantity__gt=F('issued_quantity'),
    ).exists()


def _resolve_requisition_line(line):
    """The requisition line a material-issue line fulfils — the explicit stamp, else the PO
    provenance (``purchase_order_line.tagged_requisition_line``). Mirrors
    ``fulfilment_sync.resolve_requisition_line_for`` with pure attribute navigation."""
    req_line = getattr(line, 'requisition_line', None)
    if req_line is not None:
        return req_line
    po_line = getattr(line, 'purchase_order_line', None)
    if po_line is not None:
        return getattr(po_line, 'tagged_requisition_line', None)
    return None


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
