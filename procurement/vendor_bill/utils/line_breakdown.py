"""
Per-line view of a vendor bill's charges and deductions.

A bill's PO adjustments (freight, rebates, retention …) are stored once per bill. To show them
as columns on the line items, each adjustment's invoiced amount is split across the GOODS lines:

  * by the line's own PO share (``expected_breakdown.adjustments``) when the bill has one, so a
    bill at PO terms shows exactly the PO's split, and an overridden amount is scaled pro rata;
  * otherwise by line gross (billed qty × invoice price), then equally.

Shares are rounded to 0.001 with the remainder given to the largest fractions, so every
column adds up to the bill's figure exactly. Display only — nothing here posts.
"""

from decimal import Decimal, ROUND_DOWN

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


def _dec(value):
    return Decimal(str(value or 0))


def _allocate(total, weights):
    """Split ``total`` over ``weights`` ({key: weight}) into 0.001 steps that sum to ``total``."""
    keys = list(weights)
    if not keys or total == _ZERO:
        return {k: _ZERO for k in keys}
    weight_sum = sum(weights.values(), _ZERO)
    if weight_sum <= _ZERO:
        weights = {k: Decimal('1') for k in keys}
        weight_sum = Decimal(len(keys))
    raw = {k: total * weights[k] / weight_sum for k in keys}
    shares = {k: raw[k].quantize(_THREE, rounding=ROUND_DOWN) for k in keys}
    remainder = int(((total - sum(shares.values(), _ZERO)) / _THREE).to_integral_value())
    for k in sorted(keys, key=lambda k: raw[k] - shares[k], reverse=True)[:max(remainder, 0)]:
        shares[k] += _THREE
    return shares


def line_adjustment_shares(lines, adjustments):
    """
    ``{line_pk: {adjustment_pk: amount}}`` — each adjustment's invoiced amount split over the
    GOODS lines (amounts unsigned; the adjustment's direction gives the sign).
    """
    from procurement.vendor_bill.models import ChargeType

    goods = [l for l in lines if l.charge_type == ChargeType.GOODS]
    result = {l.pk: {} for l in lines}
    if not goods:
        return result

    for adj in adjustments:
        expected = {}
        for line in goods:
            rows = (line.expected_breakdown or {}).get('adjustments') or []
            expected[line.pk] = sum(
                (_dec(r.get('amount')) for r in rows
                 if adj.po_adjustment_id is not None and str(r.get('id')) == str(adj.po_adjustment_id)),
                _ZERO,
            )
        if sum(expected.values(), _ZERO) > _ZERO:
            weights = expected
        else:
            weights = {l.pk: _dec(l.billed_quantity) * _dec(l.invoice_unit_price) for l in goods}
        for line_pk, share in _allocate(_dec(adj.amount), weights).items():
            result[line_pk][adj.pk] = share
    return result
