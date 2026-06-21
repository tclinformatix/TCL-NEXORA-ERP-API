"""
Budget variance maths (pure). Variance = planned − (committed + actual);
positive variance = under budget, negative = overrun.
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')


def _q(value):
    return Decimal(value or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def variance_figures(planned, committed, actual):
    """Return the five base-currency figures for one variance group."""
    planned = Decimal(planned or 0)
    committed = Decimal(committed or 0)
    actual = Decimal(actual or 0)
    variance = planned - (committed + actual)
    pct = (variance / planned * Decimal('100')) if planned else Decimal('0')
    return {
        'planned_base': _q(planned),
        'committed_base': _q(committed),
        'actual_base': _q(actual),
        'variance_base': _q(variance),
        'variance_pct': pct.quantize(Q3, rounding=ROUND_HALF_UP),
    }


def compute_variance_rows(planned_by_type, actual_by_type, committed_total=Decimal('0')):
    """
    Build per-cost_type variance rows plus a version-level TOTAL row.

    ``planned_by_type`` / ``actual_by_type`` are {cost_type: amount}. Committed is
    only known at the version level (open POs/requisitions for the project), so it
    lands on the TOTAL row with ``cost_type=None``.
    """
    rows = []
    cost_types = set(planned_by_type) | set(actual_by_type)
    total_planned = Decimal('0')
    total_actual = Decimal('0')
    for cost_type in sorted(cost_types):
        planned = Decimal(planned_by_type.get(cost_type) or 0)
        actual = Decimal(actual_by_type.get(cost_type) or 0)
        total_planned += planned
        total_actual += actual
        rows.append({'cost_type': cost_type, **variance_figures(planned, Decimal('0'), actual)})

    total = {'cost_type': None, **variance_figures(total_planned, committed_total, total_actual)}
    rows.append(total)
    return rows
