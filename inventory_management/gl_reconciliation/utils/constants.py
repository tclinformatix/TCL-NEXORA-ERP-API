"""
Shared vocabulary for the inventory ↔ GL reconciliation.

Two facts the whole reconciliation depends on live here so they are declared once
and can be audited in one place:

  1. Which journal statuses constitute a GL balance.
  2. Which documents are allowed to move the inventory control accounts.
"""

from decimal import Decimal

# A REVERSED entry stays in the ledger offset by its POSTED mirror (see
# PostingEngine.reverse_entry: the mirror is created POSTED, the original flipped to
# REVERSED), so BOTH must be counted for reversals to net to zero. DRAFT/SUBMITTED are
# not balances yet. This is the same rule BankAccountService.BALANCE_STATUSES uses; it
# is re-declared here rather than imported so inventory does not depend on bank_management.
BALANCE_STATUSES = ('POSTED', 'REVERSED')

# Statuses that mean "this voucher exists but has not hit the ledger". Stock that has
# already moved behind one of these is a timing difference, not a real variance.
UNPOSTED_STATUSES = ('DRAFT', 'SUBMITTED', 'RESUBMITTED')

_ZERO = Decimal('0')


# ── Documents entitled to touch an inventory control account ──────────────────
# `(app_label, model_name)` as ContentType stores them (model_name lowercased).
# A posting to a control account whose entry's `external_model_content_type` is NOT
# in this set is, by definition, a manual or foreign-module posting — the single most
# common real-world cause of inventory/GL divergence, and bucket VOUCHER_WITHOUT_STOCK.
INVENTORY_SOURCE_MODELS = (
    ('manage_material_recieve', 'goodsreceiptnote'),
    ('material_issue', 'materialissue'),
    ('stock_transfer', 'stocktransfer'),
    ('stock_adjustment', 'stockadjustment'),
    ('opening_stock', 'openingstock'),
    ('purchase_debit_note', 'procurementdebitnote'),
)


def inventory_source_content_type_ids():
    """
    ContentType ids for the documents allowed to move inventory control accounts.
    Missing models are skipped rather than raising — an app may not be installed in
    every deployment, and a reconciliation must never fail closed on a lookup.
    """
    from django.contrib.contenttypes.models import ContentType

    ids = []
    for app_label, model in INVENTORY_SOURCE_MODELS:
        ct = ContentType.objects.filter(app_label=app_label, model=model).first()
        if ct is not None:
            ids.append(ct.id)
    return ids
