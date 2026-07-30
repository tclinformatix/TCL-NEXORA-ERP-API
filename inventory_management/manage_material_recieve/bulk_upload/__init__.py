"""
Bulk upload for goods receipts (both sources: purchase order and requisition-general).

Both specs commit through `utils/grn_creation_service.py`, which is the same code
the screens use — a receipt created from a spreadsheet is indistinguishable from
one keyed in by hand, and every partial-receipt ceiling still applies.

Receipts land in DRAFT. Approval stays a deliberate act, so the companion action is
Bulk Submit rather than bulk approval.
"""
