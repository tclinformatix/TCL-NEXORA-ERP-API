"""
WIP revised-estimate methods (pure functions).

Three ways to revise a contract's total estimated cost (EAC) for the WIP report, on top of
the EVM/CPI rolling forecast (`engine_core.budget.forecast`):

  * **percentage-complete** — revised total estimated cost = actual cost ÷ estimated % complete.
  * **units-complete**      — % complete = units completed ÷ units budgeted (from WorkMeasurement
                              cumulative qty ÷ BOQ qty), then EAC = actual ÷ %.
  * **cost-to-finish**      — revised total estimated cost = spent-to-date + estimate-to-finish (ETC).

All return {'eac_base', 'etc_base', 'percent_complete', 'method'}. Inputs are validated
(range/sanity, no divide-by-zero) to avoid the "entering figures incorrectly" WIP pitfall.
No I/O — the caller (RollingForecastUtils.recompute) persists the result.
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')
_ZERO = Decimal('0')
_ONE = Decimal('1')
_HUNDRED = Decimal('100')

WIP_METHODS = ('percent_complete', 'units_complete', 'cost_to_finish')


def _d(v):
    return Decimal(str(v)) if v not in (None, '') else _ZERO


def _q(v):
    return Decimal(v or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def _clamp_fraction(fraction):
    if fraction < _ZERO:
        return _ZERO
    if fraction > _ONE:
        return _ONE
    return fraction


def revised_estimate(method, *, actual, estimated_percent_complete=None,
                     units_completed=None, units_budgeted=None, estimate_to_finish=None):
    """
    Compute the revised total estimated cost (EAC) + ETC + % complete for a WIP method.

    Raises ValueError on bad inputs (non-positive % / units / divide-by-zero) so the caller
    surfaces a clean validation error rather than persisting a wrong figure.
    """
    actual = _d(actual)

    if method == 'percent_complete':
        pct = _d(estimated_percent_complete)
        if pct <= _ZERO or pct > _HUNDRED:
            raise ValueError("estimated_percent_complete must be between 0 (exclusive) and 100.")
        fraction = _clamp_fraction(pct / _HUNDRED)
        eac = actual / fraction
        etc = eac - actual
        percent = pct

    elif method == 'units_complete':
        ub = _d(units_budgeted)
        uc = _d(units_completed)
        if ub <= _ZERO:
            raise ValueError("units_budgeted must be greater than zero.")
        if uc < _ZERO:
            raise ValueError("units_completed cannot be negative.")
        fraction = _clamp_fraction(uc / ub)
        if fraction <= _ZERO:
            raise ValueError("units_completed must be greater than zero to derive a revised estimate.")
        eac = actual / fraction
        etc = eac - actual
        percent = fraction * _HUNDRED

    elif method == 'cost_to_finish':
        etc = _d(estimate_to_finish)
        if etc < _ZERO:
            raise ValueError("estimate_to_finish cannot be negative.")
        eac = actual + etc
        percent = (actual / eac * _HUNDRED) if eac > _ZERO else _ZERO

    else:
        raise ValueError(f"Unknown WIP estimate method: {method}")

    return {
        'eac_base': _q(eac),
        'etc_base': _q(max(etc, _ZERO)),
        'percent_complete': _q(percent),
        'method': method,
    }
