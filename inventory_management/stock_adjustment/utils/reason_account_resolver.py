"""
Stock Adjustment Reason → GL Account Resolver
=============================================
Resolves the gain/loss account a stock adjustment should post to, given its reason code.

Resolution order:
  1. StockAdjustmentReasonAccount(company, reason_code, is_active=True).gl_account
  2. ItemCategory.adjustment_account  (today's behaviour — the fallback)

A company that has configured no mappings keeps posting exactly as it always did, so this
is additive: nothing changes until someone maps a reason.
"""

from inventory_management.stock_adjustment.models import StockAdjustmentReasonAccount


class ReasonAccountResolver:
    """Per-document resolver. Instantiate once per posting run — the journal service loops
    item categories, and the mapping is document-wide, so the lookup is cached."""

    def __init__(self):
        self._cache = {}

    def resolve(self, company, reason_code):
        """Mapped account for this (company, reason), or None when unmapped."""
        if not company or not reason_code:
            return None
        key = (getattr(company, 'pk', company), reason_code)
        if key not in self._cache:
            mapping = StockAdjustmentReasonAccount.objects.select_related('gl_account').filter(
                company=company, reason_code=reason_code, is_active=True,
            ).first()
            self._cache[key] = mapping.gl_account if mapping else None
        return self._cache[key]

    def effective_account(self, company, reason_code, category):
        """Account to post the gain/loss leg to — mapping first, category account second."""
        return self.resolve(company, reason_code) or getattr(category, 'adjustment_account', None)


def resolve_reason_account(company, reason_code):
    """Convenience one-shot (no caching) for serializers / previews."""
    return ReasonAccountResolver().resolve(company, reason_code)
