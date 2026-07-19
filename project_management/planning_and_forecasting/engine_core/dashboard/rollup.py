"""
Pure roll-up of child KPI bundles → a parent bundle (Phase 8).

ORM-free. Used to aggregate project snapshots → program, and program snapshots →
portfolio. Ratio metrics are averaged, counts/money are summed, dates take the
latest, and the risk lists/trends are merged. The caller re-runs ``compute_health``
on the rolled-up bundle so a parent's RAG is derived identically to a leaf's.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from .assemble import SECTION_KEYS, build_kpi_bundle


# Metrics that average across children (rates/indices/percentages).
AVG_KEYS = {
    'spi', 'sv_days', 'pct_complete_planned', 'pct_complete_actual', 'velocity',
    'cpi', 'budget_vs_actual_pct', 'contingency_used_pct', 'burn_rate',
    'avg_utilisation', 'bench_pct', 'capacity_vs_demand', 'skill_coverage',
    'ncr_closure_rate', 'capa_closure_rate', 'first_pass_yield', 'rework_pct',
    'on_time_pct', 'on_budget_pct', 'strategic_alignment_pct', 'cash_runway',
}

# Metrics that sum across children (counts + money + exposure).
SUM_KEYS = {
    'milestones_due', 'milestones_hit', 'milestones_missed', 'slip_days', 'critical_path_len',
    'cv', 'bac', 'eac', 'etc', 'vac', 'forecast_cost',
    'planned_inflow', 'planned_outflow', 'net', 'cumulative',
    'overallocation_count', 'high_critical_count', 'open_issues', 'overdue_responses',
    'open_defects', 'critical_defects', 'ncr_open', 'open_risk_exposure',
}

# Metrics taking the latest date across children.
MAXDATE_KEYS = {'forecast_finish'}


def _num(value):
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _agg_numeric(values, average):
    nums = [n for n in (_num(v) for v in values) if n is not None]
    if not nums:
        return None
    total = sum(nums, Decimal('0'))
    result = (total / len(nums)) if average else total
    # tidy: integers stay ints, ratios keep up to 4dp as str
    if result == result.to_integral_value():
        return int(result)
    return str(result.quantize(Decimal('0.0001')).normalize())


def _agg_maxdate(values):
    dates = []
    for v in values:
        if not v:
            continue
        try:
            dates.append(date.fromisoformat(v) if isinstance(v, str) else v)
        except (ValueError, TypeError):
            continue
    return max(dates).isoformat() if dates else None


def _merge_top_risks(bundles, n=10):
    merged = []
    for b in bundles:
        merged.extend((b.get('risk') or {}).get('top_risks') or [])
    merged.sort(key=lambda r: _num(r.get('exposure')) or Decimal('0'), reverse=True)
    return merged[:n]


def _merge_risk_trend(bundles):
    out = defaultdict(lambda: {'count': 0, 'exposure': Decimal('0')})
    for b in bundles:
        trend = (b.get('risk') or {}).get('risk_trend') or []
        for cell in trend:
            out[cell.get('period')]['count'] += int(cell.get('count', 0) or 0)
            out[cell.get('period')]['exposure'] += _num(cell.get('exposure')) or Decimal('0')
    return [
        {'period': period, 'count': c['count'], 'exposure': str(c['exposure'])}
        for period, c in sorted(out.items())
    ]


def rollup(child_bundles):
    """Aggregate a list of child KPI bundles into one parent bundle (same shape)."""
    child_bundles = [b for b in (child_bundles or []) if b]
    if not child_bundles:
        return build_kpi_bundle({})

    parts = {}
    for section, keys in SECTION_KEYS.items():
        section_out = {}
        for key in keys:
            values = [(b.get(section) or {}).get(key) for b in child_bundles]
            if key == 'top_risks':
                section_out[key] = _merge_top_risks(child_bundles, 5)
            elif key == 'risk_trend':
                section_out[key] = _merge_risk_trend(child_bundles)
            elif key in MAXDATE_KEYS:
                section_out[key] = _agg_maxdate(values)
            elif key in AVG_KEYS:
                section_out[key] = _agg_numeric(values, average=True)
            elif key in SUM_KEYS:
                section_out[key] = _agg_numeric(values, average=False)
            else:
                section_out[key] = None  # set by the service (e.g. composite_health)
        parts[section] = section_out
    return build_kpi_bundle(parts)
