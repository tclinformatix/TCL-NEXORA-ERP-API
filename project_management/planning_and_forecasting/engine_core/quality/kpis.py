"""
Pure quality-KPI computation (no ORM, no Django).

``compute_quality_kpis`` takes a dict of raw counts (gathered by the Utils layer,
including material QC rolled up by project from inventory) and returns the derived
ratios for a ``QualityKPISnapshot``. All ratios are division-guarded.

Expected ``counts`` keys (all optional, default 0):
    total_defects, open_defects, critical_defects,
    ncr_count, ncr_closed,
    capa_count, capa_closed,
    inspections_total, inspections_passed, inspections_first_pass, rework_count,
    material_total, material_passed,
    cost_of_nonconformance
"""

from decimal import Decimal, ROUND_HALF_UP

_HUNDRED = Decimal('100')
_PCT_Q = Decimal('0.01')
_DENS_Q = Decimal('0.001')


def _g(counts, key):
    try:
        return Decimal(str(counts.get(key, 0) or 0))
    except Exception:
        return Decimal('0')


def _pct(numerator, denominator):
    if denominator <= 0:
        return Decimal('0.00')
    return (numerator / denominator * _HUNDRED).quantize(_PCT_Q, rounding=ROUND_HALF_UP)


def compute_quality_kpis(counts):
    """Return the derived KPI dict for a QualityKPISnapshot from raw counts."""
    total_defects = _g(counts, 'total_defects')
    open_defects = _g(counts, 'open_defects')
    critical_defects = _g(counts, 'critical_defects')
    ncr_count = _g(counts, 'ncr_count')
    ncr_closed = _g(counts, 'ncr_closed')
    capa_count = _g(counts, 'capa_count')
    capa_closed = _g(counts, 'capa_closed')

    insp_total = _g(counts, 'inspections_total')
    insp_passed = _g(counts, 'inspections_passed')
    insp_first_pass = _g(counts, 'inspections_first_pass')
    rework_count = _g(counts, 'rework_count')

    material_total = _g(counts, 'material_total')
    material_passed = _g(counts, 'material_passed')

    # Inspection pass-rate blends project executions + material QC by project.
    blended_total = insp_total + material_total
    blended_passed = insp_passed + material_passed

    # Defect density = defects per inspection (proxy for output volume) else raw count.
    if insp_total > 0:
        defect_density = (total_defects / insp_total).quantize(_DENS_Q, rounding=ROUND_HALF_UP)
    else:
        defect_density = total_defects.quantize(_DENS_Q, rounding=ROUND_HALF_UP)

    return {
        'open_defects': int(open_defects),
        'critical_defects': int(critical_defects),
        'ncr_count': int(ncr_count),
        'defect_density': defect_density,
        'ncr_closure_rate': _pct(ncr_closed, ncr_count),
        'capa_closure_rate': _pct(capa_closed, capa_count),
        'first_pass_yield': _pct(insp_first_pass, insp_total),
        'rework_pct': _pct(rework_count, insp_total),
        'inspection_pass_rate': _pct(blended_passed, blended_total),
        'cost_of_nonconformance': _g(counts, 'cost_of_nonconformance').quantize(_DENS_Q, rounding=ROUND_HALF_UP),
    }
