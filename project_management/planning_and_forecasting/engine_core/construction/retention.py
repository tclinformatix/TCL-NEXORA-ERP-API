"""
Retention & advance recovery — pure functions.

Retention is withheld per bill at `retention_pct`, accruing only up to a cap of
`retention_cap_pct × contract_value`. Advance recovery deducts `recovery_pct` of the
gross from each bill until the advance balance reaches zero. No I/O.
"""

from decimal import Decimal

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')
_Q = Decimal('0.001')


def _d(v):
    return Decimal(str(v)) if v is not None else _ZERO


def retention_for_bill(gross, retention_pct, *, prior_cumulative_retention=_ZERO,
                       contract_value=None, retention_cap_pct=None):
    """
    Retention to withhold on this bill = gross × retention_pct, capped so cumulative
    retention never exceeds retention_cap_pct × contract_value.
    """
    base = (_d(gross) * _d(retention_pct) / _HUNDRED)
    if contract_value is not None and retention_cap_pct:
        cap = _d(contract_value) * _d(retention_cap_pct) / _HUNDRED
        room = cap - _d(prior_cumulative_retention)
        if room <= _ZERO:
            return _ZERO
        base = min(base, room)
    return max(base, _ZERO).quantize(_Q)


def advance_recovery_for_bill(gross, recovery_pct, *, outstanding_balance):
    """Advance recovery this bill = min(gross × recovery_pct, outstanding advance balance)."""
    want = _d(gross) * _d(recovery_pct) / _HUNDRED
    return max(min(want, _d(outstanding_balance)), _ZERO).quantize(_Q)


def retention_balance(held, released):
    return (_d(held) - _d(released)).quantize(_Q)
