"""
Construction WIP report assembly — pure function.

Given the figures the service has gathered for a contract/project, produce every field of
the WIP (work-in-progress / contract status) report and the over/under-billing position.
No I/O — the caller (`WIPReportUtils.wip_report`) sources the inputs from the DB.

Definitions (the user's spec):
  * % completion        = total costs to date ÷ revised estimated cost (cost method),
                          or a measured % override.
  * earned revenue      = % complete × current contract value.
  * over/under-billed   = earned revenue − billed to date.
        net > 0  → **underbilled** → unbilled receivable (contract asset),
        net < 0  → **overbilled**  → deferred revenue (contract liability).
  * gross profit to date = earned revenue − costs to date.
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')
_ZERO = Decimal('0')
_ONE = Decimal('1')
_HUNDRED = Decimal('100')


def _d(v):
    return Decimal(str(v)) if v not in (None, '') else _ZERO


def _q(v):
    return Decimal(v or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def build_wip_report(*, contract_value, original_estimated_cost, revised_estimated_cost,
                     costs_to_date, committed_costs=_ZERO, billed_to_date=_ZERO,
                     revenue_received_to_date=_ZERO, percent_override=None,
                     wip_outstanding=_ZERO, wip_relieved=_ZERO):
    """
    Return the assembled WIP report dict. All money is base currency.

    ``contract_value=None`` means the project has no contract yet -- which is
    not the same as a contract worth nothing. Both profit figures are measured
    against the contract value, so without one they are not numbers at all and
    come back as ``None``. Collapsing the two cases reported
    ``0 - revised_estimated_cost``: every pre-contract project with a budget
    showed its entire budget as an estimated loss (a demo project with a
    3.74 Cr budget and no contract read "estimated gross profit -3.74 Cr").
    """
    contract_known = contract_value is not None
    contract_value = _d(contract_value)
    original_estimated_cost = _d(original_estimated_cost)
    revised_estimated_cost = _d(revised_estimated_cost)
    costs_to_date = _d(costs_to_date)
    committed_costs = _d(committed_costs)
    billed_to_date = _d(billed_to_date)
    revenue_received_to_date = _d(revenue_received_to_date)

    # % completion (authoritative for over/under-billing) — cost method unless overridden.
    if percent_override is not None:
        fraction = _d(percent_override) / _HUNDRED
    elif revised_estimated_cost > _ZERO:
        fraction = costs_to_date / revised_estimated_cost
    else:
        fraction = _ZERO
    if fraction < _ZERO:
        fraction = _ZERO
    if fraction > _ONE:
        fraction = _ONE

    earned_revenue = (contract_value * fraction)
    net = earned_revenue - billed_to_date
    underbilled = net if net > _ZERO else _ZERO          # unbilled receivable (asset)
    overbilled = (-net) if net < _ZERO else _ZERO        # deferred revenue (liability)

    estimated_gross_profit = (contract_value - revised_estimated_cost) if contract_known else None
    gross_profit_to_date = (earned_revenue - costs_to_date) if contract_known else None
    cost_to_complete = revised_estimated_cost - costs_to_date

    return {
        # headline figures (the user's listed fields)
        'total_contract_value': _q(contract_value),
        'revenue_received_to_date': _q(revenue_received_to_date),
        'original_estimated_cost': _q(original_estimated_cost),
        'amount_billed_to_date': _q(billed_to_date),
        'revised_estimated_cost': _q(revised_estimated_cost),
        'percent_complete': _q(fraction * _HUNDRED),
        'total_costs_to_date': _q(costs_to_date),
        'committed_costs': _q(committed_costs),
        'cost_to_complete': _q(max(cost_to_complete, _ZERO)),
        # earned value + over/under-billing
        'earned_revenue': _q(earned_revenue),
        'over_under_billed': _q(net),                    # signed: + underbilled / − overbilled
        'underbilled_unbilled_receivable': _q(underbilled),
        'overbilled_deferred_revenue': _q(overbilled),
        'billing_status': 'underbilled' if net > _ZERO else ('overbilled' if net < _ZERO else 'balanced'),
        # profitability
        'estimated_gross_profit': _q(estimated_gross_profit) if contract_known else None,
        'gross_profit_to_date': _q(gross_profit_to_date) if contract_known else None,
        # WIP subledger position
        'wip_outstanding': _q(wip_outstanding),
        'wip_relieved': _q(wip_relieved),
    }
