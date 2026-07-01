"""
Price escalation — pure functions (cost-index clauses).

A weighted cost-index escalation: for each component index i with weight w_i, the
escalation fraction is w_i × (current_i / base_i − 1); the period factor is their sum.
Weights come from the contract's `escalation_formula` JSON (default: equal weights).
No I/O — callers persist the `PriceEscalation` row.
"""

from decimal import Decimal

_ZERO = Decimal('0')


def _d(v):
    return Decimal(str(v)) if v is not None else _ZERO


def compute_escalation_factor(base_indices, current_indices, weights=None):
    """
    Weighted escalation factor across cost indices.

    base_indices / current_indices: {index_name: value}. weights: {index_name: weight}
    (defaults to equal weights summing to 1 across the indices present in both).
    """
    base_indices = base_indices or {}
    current_indices = current_indices or {}
    keys = [k for k in base_indices if k in current_indices and _d(base_indices[k]) > _ZERO]
    if not keys:
        return _ZERO
    if weights:
        w = {k: _d(weights.get(k, 0)) for k in keys}
    else:
        equal = Decimal('1') / Decimal(len(keys))
        w = {k: equal for k in keys}
    factor = _ZERO
    for k in keys:
        ratio = _d(current_indices[k]) / _d(base_indices[k])
        factor += w[k] * (ratio - Decimal('1'))
    return factor.quantize(Decimal('0.000001'))


def compute_escalation_amount(applicable_value, factor):
    """Escalation amount = applicable work value × escalation factor (may be negative)."""
    return (_d(applicable_value) * _d(factor)).quantize(Decimal('0.001'))
