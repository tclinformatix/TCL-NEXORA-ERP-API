"""
Risk analytics — matrix, heatmap, exposure, top-N and trend.

Pure functions over an iterable of risk-like objects (``Risk`` instances or dicts
exposing the same attributes). No I/O / no mutation — the calling service supplies
the queryset and persists/returns the resulting DTOs. Reused by dashboards/reports
(Phases 8/9) so the numbers are computed in exactly one place.
"""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from .scoring import score_risk, bucket_priority

Q3 = Decimal('0.001')


def _q(value):
    return Decimal(value if value is not None else 0).quantize(Q3, rounding=ROUND_HALF_UP)


def _get(risk, name, default=None):
    if isinstance(risk, dict):
        return risk.get(name, default)
    return getattr(risk, name, default)


def _levels(config, key):
    if config is None:
        return []
    levels = config.get(key) if isinstance(config, dict) else getattr(config, key, None)
    return levels or []


def _exposure_of(risk):
    """Per-risk exposure = residual_score × cost_impact_amount."""
    residual = Decimal(str(_get(risk, 'residual_score', 0) or 0))
    cost = Decimal(str(_get(risk, 'cost_impact_amount', 0) or 0))
    return _q(residual * cost)


def build_matrix(risks, config, include_exposure=False):
    """
    Count risks per (probability_level, impact_level) cell of the configured grid.
    Cell position uses the *inherent* levels. Each cell carries the cell score,
    its bucketed priority, the count, drill-down ``risk_ids`` and (optionally) the
    summed exposure.
    """
    prob_levels = _levels(config, 'probability_levels')
    impact_levels = _levels(config, 'impact_levels')

    buckets = defaultdict(list)
    for r in risks:
        p = _get(r, 'probability_level')
        i = _get(r, 'impact_level')
        buckets[(p, i)].append(r)

    cells = []
    # Build the full grid when the config defines levels; otherwise only seen cells.
    if prob_levels and impact_levels:
        coords = [(int(p.get('level')), int(i.get('level')))
                  for p in prob_levels for i in impact_levels]
    else:
        coords = sorted(buckets.keys(), key=lambda c: (c[0] or 0, c[1] or 0))

    total = 0
    for (p, i) in coords:
        members = buckets.get((p, i), [])
        cell_score = score_risk(p, i, config)
        cell = {
            'probability_level': p,
            'impact_level': i,
            'score': str(cell_score),
            'priority': bucket_priority(cell_score, config),
            'count': len(members),
            'risk_ids': [str(_get(m, 'id')) for m in members],
        }
        if include_exposure:
            cell['exposure'] = str(_q(sum((_exposure_of(m) for m in members), Decimal('0'))))
        cells.append(cell)
        total += len(members)

    out = {
        'scoring': config.get('scoring') if isinstance(config, dict) else getattr(config, 'scoring', None),
        'probability_levels': [{'level': p.get('level'), 'label': p.get('label')} for p in prob_levels],
        'impact_levels': [{'level': i.get('level'), 'label': i.get('label')} for i in impact_levels],
        'cells': cells,
        'total': total,
    }
    return out


def build_heatmap(risks, config):
    """Matrix with per-cell exposure + an overall priority breakdown."""
    matrix = build_matrix(risks, config, include_exposure=True)
    by_priority = defaultdict(int)
    for r in risks:
        by_priority[_get(r, 'priority', 'low')] += 1
    matrix['priority_breakdown'] = dict(by_priority)
    matrix['total_exposure'] = str(_q(sum((_exposure_of(r) for r in risks), Decimal('0'))))
    return matrix


def total_exposure(risks):
    """
    Σ(residual_score × cost_impact) plus the simple cost-impact total and a
    breakdown by priority — the read-only surface Phase 3/8 consume.
    """
    risks = list(risks)
    score_exposure = _q(sum((_exposure_of(r) for r in risks), Decimal('0')))
    cost_total = _q(sum((Decimal(str(_get(r, 'cost_impact_amount', 0) or 0)) for r in risks), Decimal('0')))
    by_priority = defaultdict(lambda: {'count': 0, 'exposure': Decimal('0'), 'cost_impact': Decimal('0')})
    for r in risks:
        p = _get(r, 'priority', 'low')
        by_priority[p]['count'] += 1
        by_priority[p]['exposure'] += _exposure_of(r)
        by_priority[p]['cost_impact'] += Decimal(str(_get(r, 'cost_impact_amount', 0) or 0))
    return {
        'risk_count': len(risks),
        'score_exposure': str(score_exposure),
        'cost_impact_total': str(cost_total),
        'by_priority': {
            k: {'count': v['count'], 'exposure': str(_q(v['exposure'])),
                'cost_impact': str(_q(v['cost_impact']))}
            for k, v in by_priority.items()
        },
    }


def top_risks(risks, n=10):
    """Top-N by exposure (residual_score × cost_impact), tie-broken by residual_score."""
    ranked = sorted(
        risks,
        key=lambda r: (_exposure_of(r), Decimal(str(_get(r, 'residual_score', 0) or 0))),
        reverse=True,
    )
    out = []
    for r in ranked[:n]:
        out.append({
            'id': str(_get(r, 'id')),
            'risk_ref': _get(r, 'risk_ref'),
            'title': _get(r, 'title'),
            'priority': _get(r, 'priority'),
            'residual_score': str(_get(r, 'residual_score', 0)),
            'cost_impact_amount': str(_get(r, 'cost_impact_amount', 0)),
            'exposure': str(_exposure_of(r)),
        })
    return out


def risk_trend(risks, date_field='identified_date'):
    """
    Bucket risks by month (from ``date_field`` falling back to created date) →
    count + exposure per ``YYYY-MM``. A model-free trend computable from current
    state (a materialised snapshot table can replace this later without API change).
    """
    buckets = defaultdict(lambda: {'count': 0, 'exposure': Decimal('0')})
    for r in risks:
        d = _get(r, date_field) or _get(r, 'created_at')
        if d is None:
            continue
        key = d.strftime('%Y-%m')
        buckets[key]['count'] += 1
        buckets[key]['exposure'] += _exposure_of(r)
    return [
        {'period': k, 'count': v['count'], 'exposure': str(_q(v['exposure']))}
        for k, v in sorted(buckets.items())
    ]
