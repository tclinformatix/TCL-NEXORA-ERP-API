"""
Physical (BOQ-quantity-based) earned value — pure functions.

Construction progress is authoritative when measured by physical BOQ quantity rather
than effort. These helpers turn cumulative `WorkMeasurement` quantities into:
  * physical % per BOQ line  = cumulative_qty / BOQ quantity (capped at 100% unless VO)
  * physical earned value    = Σ (cumulative_qty × rate)

Inputs are plain values / dicts (querysets resolved by the caller); outputs are dicts.
No I/O — the service persists the results (TaskProgressLog writeback, Phase 4 EVM feed).
"""

from decimal import Decimal

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')


def _d(value):
    return Decimal(str(value)) if value is not None else _ZERO


def physical_progress_pct(cumulative_qty, boq_qty, *, cap=True):
    """Physical % complete for a BOQ line = cumulative measured ÷ BOQ quantity."""
    boq_qty = _d(boq_qty)
    if boq_qty <= _ZERO:
        return _ZERO
    pct = (_d(cumulative_qty) / boq_qty) * _HUNDRED
    if cap and pct > _HUNDRED:
        return _HUNDRED
    return pct.quantize(Decimal('0.01'))


def physical_earned_value(cumulative_qty, rate):
    """Physical earned value contribution of a BOQ line = cumulative_qty × rate."""
    return (_d(cumulative_qty) * _d(rate)).quantize(Decimal('0.001'))


def aggregate_physical_evm(lines):
    """
    Roll up physical progress + earned value across BOQ lines.

    ``lines`` is an iterable of dicts with keys:
        boq_line_id, boq_qty, cumulative_qty, rate, (optional) boq_value
    Returns a per-line breakdown plus project totals (earned value, weighted %).
    """
    breakdown = []
    total_ev = _ZERO
    total_boq_value = _ZERO
    for line in lines:
        boq_qty = _d(line.get('boq_qty'))
        rate = _d(line.get('rate'))
        cum_qty = _d(line.get('cumulative_qty'))
        boq_value = _d(line.get('boq_value')) if line.get('boq_value') is not None else (boq_qty * rate)
        ev = physical_earned_value(cum_qty, rate)
        pct = physical_progress_pct(cum_qty, boq_qty)
        total_ev += ev
        total_boq_value += boq_value
        breakdown.append({
            'boq_line_id': line.get('boq_line_id'),
            'boq_qty': boq_qty,
            'cumulative_qty': cum_qty,
            'rate': rate,
            'boq_value': boq_value,
            'physical_pct': pct,
            'earned_value': ev,
        })
    overall_pct = ((total_ev / total_boq_value) * _HUNDRED).quantize(Decimal('0.01')) if total_boq_value > _ZERO else _ZERO
    return {
        'lines': breakdown,
        'total_earned_value': total_ev,
        'total_boq_value': total_boq_value,
        'overall_physical_pct': overall_pct,
    }
