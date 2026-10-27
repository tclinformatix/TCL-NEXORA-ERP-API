"""
How every ledger movement type rolls up on the movement reports.

A reversal is folded into the group it reverses rather than shown separately —
a cancelled receipt reduces receipts, it is not an issue. That keeps
``Opening + Receipts − Issues + Transfers In − Transfers Out + Other = Closing``
true, and stops reversals being double-counted as activity.
"""

from inventory_management.stock_management.models import StockMovementType as MT

RECEIPTS = 'receipts'
ISSUES = 'issues'
TRANSFER_IN = 'transfer_in'
TRANSFER_OUT = 'transfer_out'
OTHER = 'other'

GROUP_LABELS = {
    RECEIPTS: 'Receipts',
    ISSUES: 'Issues',
    TRANSFER_IN: 'Transfers In',
    TRANSFER_OUT: 'Transfers Out',
    OTHER: 'Adjustments & QC',
}

# movement type -> (group, sign) where sign is +1 for an inflow to the group's
# natural direction and -1 for a reversal of it.
MOVEMENT_GROUPS = {
    MT.PURCHASE_RECEIPT: (RECEIPTS, 1),
    MT.REVERSAL_RECEIPT: (RECEIPTS, -1),
    MT.REQUISITION_RECEIPT: (RECEIPTS, 1),
    MT.REVERSAL_REQUISITION_RECEIPT: (RECEIPTS, -1),
    MT.OPENING_STOCK: (RECEIPTS, 1),
    MT.SALES_RETURN: (RECEIPTS, 1),
    MT.QC_RECEIPT_QUARANTINE: (RECEIPTS, 1),
    MT.SALES_RETURN_REVERSAL: (RECEIPTS, -1),
    MT.PRODUCTION_RECEIPT: (RECEIPTS, 1),
    MT.BYPRODUCT_RECEIPT: (RECEIPTS, 1),
    MT.SCRAP_RECEIPT: (RECEIPTS, 1),
    MT.PRODUCTION_RECEIPT_REVERSAL: (RECEIPTS, -1),

    MT.MATERIAL_ISSUE_OUT: (ISSUES, 1),
    MT.MATERIAL_ISSUE_REVERSAL: (ISSUES, -1),
    MT.SALES_ISSUE: (ISSUES, 1),
    MT.SALES_ISSUE_REVERSAL: (ISSUES, -1),
    MT.PRODUCTION_ISSUE: (ISSUES, 1),
    MT.PRODUCTION_RETURN: (ISSUES, -1),

    MT.INTERNAL_TRANSFER_IN: (TRANSFER_IN, 1),
    MT.INTERNAL_TRANSFER_OUT: (TRANSFER_OUT, 1),

    MT.ADJUSTMENT_IN: (OTHER, 1),
    MT.ADJUSTMENT_OUT: (OTHER, 1),
    MT.VALUE_ADJUSTMENT_OUT: (OTHER, 1),
    MT.QC_RELEASE_IN: (OTHER, 1),
    MT.QC_RELEASE_OUT: (OTHER, 1),
    MT.QC_REJECT_OUT: (OTHER, 1),
    MT.QC_SCRAP_OUT: (OTHER, 1),
}

# Groups whose column is stated as a positive outflow rather than a signed net.
OUTFLOW_GROUPS = (ISSUES, TRANSFER_OUT)


def group_of(movement_type):
    return MOVEMENT_GROUPS.get(movement_type, (OTHER, 1))


def signed_quantity(entry):
    """Net quantity effect of one ledger row (+ in, − out)."""
    return (entry.get('quantity_in') or 0) - (entry.get('quantity_out') or 0)


def signed_value(entry):
    """
    Net value effect of one ledger row.

    ``total_cost`` is always positive, so direction comes from which quantity
    column is populated. VALUE_ADJUSTMENT_OUT carries value with no quantity —
    it is a write-down, so it must read as an outflow of value.
    """
    cost = entry.get('total_cost') or 0
    if (entry.get('quantity_in') or 0) > 0:
        return cost
    if (entry.get('quantity_out') or 0) > 0:
        return -cost
    if entry.get('movement_type') == MT.VALUE_ADJUSTMENT_OUT:
        return -cost
    return 0
