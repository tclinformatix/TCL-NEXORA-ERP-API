"""
Percentage-of-completion (POC) revenue recognition — pure functions.

Construction/EPC revenue is recognised **over time** (IFRS 15), not only when billed.
Billing (the IPC, E2) already credits Revenue for the amount billed; POC posts the
*reconciling adjustment* so revenue-in-GL trends to the recognised-to-date figure, with
the contract-asset / contract-liability difference parked as:

  * **unbilled receivable** (contract asset)  when recognised > billed  — underbilled,
  * **deferred revenue**    (contract liability) when billed > recognised — overbilled.

% complete is **cost-to-cost** by default (cost incurred ÷ estimated cost); a measured-%
override (Σ cumulative WorkMeasurement ÷ BOQ) can be supplied instead. All inputs are plain
Decimals; no I/O. Inputs are guarded (clamped to 0–100%, no divide-by-zero) — the "entering
figures incorrectly" WIP pitfall.
"""

from decimal import Decimal

_ZERO = Decimal('0')
_ONE = Decimal('1')
_HUNDRED = Decimal('100')
_Q = Decimal('0.001')


def _d(v):
    return Decimal(str(v)) if v is not None else _ZERO


def compute_poc(*, contract_value, estimated_cost, cost_incurred_to_date,
                percent_override=None, billed_to_date=_ZERO,
                prior_recognised_revenue=_ZERO, prior_recognised_cost=_ZERO,
                prior_unbilled=_ZERO, prior_deferred=_ZERO):
    """
    Return the POC recognition breakdown for a contract as of a date.

    ``percent_override`` (when given) is a 0–100 percentage that wins over cost-to-cost
    (used for the measured-% method or a manual override). The signed per-account deltas
    (``d_unbilled`` / ``d_deferred`` / ``revenue_adjustment``) are what the posting service
    books this run; they self-balance: d_unbilled − d_deferred − revenue_adjustment = 0.
    """
    contract_value = _d(contract_value)
    estimated_cost = _d(estimated_cost)
    cost_incurred_to_date = _d(cost_incurred_to_date)
    billed_to_date = _d(billed_to_date)

    if percent_override is not None:
        fraction = _d(percent_override) / _HUNDRED
    elif estimated_cost > _ZERO:
        fraction = cost_incurred_to_date / estimated_cost
    else:
        fraction = _ZERO
    # Guard: clamp to [0, 1] (the "incorrect figures" pitfall).
    if fraction < _ZERO:
        fraction = _ZERO
    if fraction > _ONE:
        fraction = _ONE

    recognised_revenue_to_date = (contract_value * fraction).quantize(_Q)
    recognised_cost_to_date = (estimated_cost * fraction).quantize(_Q)
    period_revenue = (recognised_revenue_to_date - _d(prior_recognised_revenue)).quantize(_Q)
    period_cost = (recognised_cost_to_date - _d(prior_recognised_cost)).quantize(_Q)

    net_position = recognised_revenue_to_date - billed_to_date  # + unbilled asset / − deferred liability
    target_unbilled = net_position if net_position > _ZERO else _ZERO
    target_deferred = (-net_position) if net_position < _ZERO else _ZERO

    d_unbilled = (target_unbilled - _d(prior_unbilled)).quantize(_Q)
    d_deferred = (target_deferred - _d(prior_deferred)).quantize(_Q)
    revenue_adjustment = (d_unbilled - d_deferred).quantize(_Q)

    return {
        'percent_complete': (fraction * _HUNDRED).quantize(_Q),
        'recognised_revenue_to_date': recognised_revenue_to_date,
        'recognised_cost_to_date': recognised_cost_to_date,
        'period_revenue': period_revenue,
        'period_cost': period_cost,
        'billed_to_date': billed_to_date.quantize(_Q),
        'unbilled_amount': target_unbilled.quantize(_Q),
        'deferred_amount': target_deferred.quantize(_Q),
        'd_unbilled': d_unbilled,
        'd_deferred': d_deferred,
        'revenue_adjustment': revenue_adjustment,
    }
