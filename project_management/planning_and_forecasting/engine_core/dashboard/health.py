"""
Pure RAG-health engine for the dashboard (Phase 8).

ORM-free, request-free, side-effect-free — the calling service passes already-read
KPI numbers + a thresholds map and gets back a composite RAG + per-domain breakdown.
This keeps health configurable (``KPIThresholdConfig``) yet usable with zero config
via ``DEFAULT_THRESHOLDS`` (mirrors the no-config fallback in risk ``bucket_priority``).

Threshold semantics (``green_max``/``amber_max`` are ordered boundaries read by
``direction``):
- ``lower_better``  → green if value ≤ green_max, amber if value ≤ amber_max, else red.
- ``higher_better`` → green if value ≥ green_max, amber if value ≥ amber_max, else red.
"""

from decimal import Decimal, InvalidOperation


# RAG ordering for "worst-of" composition.
_RAG_RANK = {'green': 0, 'amber': 1, 'red': 2}
_RANK_RAG = {0: 'green', 1: 'amber', 2: 'red'}

# Each health sub-domain is rag'd off one representative metric pulled from the
# KPI bundle. (domain -> (bundle_section, metric_key)).
DOMAIN_METRIC = {
    'schedule': ('schedule', 'spi'),
    'cost': ('cost', 'cpi'),
    'risk': ('risk', 'high_critical_count'),
    'quality': ('quality', 'first_pass_yield'),
    'resource': ('resource', 'overallocation_count'),
}

# Built-in fallbacks used when no KPIThresholdConfig row exists for a metric.
# {metric_code: (green_max, amber_max, direction)}.
DEFAULT_THRESHOLDS = {
    'spi': (Decimal('0.95'), Decimal('0.85'), 'higher_better'),
    'cpi': (Decimal('0.95'), Decimal('0.85'), 'higher_better'),
    'high_critical_count': (Decimal('0'), Decimal('3'), 'lower_better'),
    'first_pass_yield': (Decimal('90'), Decimal('75'), 'higher_better'),
    'overallocation_count': (Decimal('0'), Decimal('2'), 'lower_better'),
}


def _to_decimal(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def rag_for_metric(value, green_max, amber_max, direction='higher_better'):
    """Return 'green'/'amber'/'red' for ``value`` against a threshold, or None when
    ``value`` is missing/unparseable (caller treats None as 'no signal')."""
    v = _to_decimal(value)
    g = _to_decimal(green_max)
    a = _to_decimal(amber_max)
    if v is None or g is None or a is None:
        return None
    if direction == 'lower_better':
        if v <= g:
            return 'green'
        if v <= a:
            return 'amber'
        return 'red'
    # higher_better (default)
    if v >= g:
        return 'green'
    if v >= a:
        return 'amber'
    return 'red'


def _threshold_for(metric_code, thresholds):
    """Resolve (green_max, amber_max, direction) for a metric from the provided
    config map, falling back to DEFAULT_THRESHOLDS."""
    if thresholds and metric_code in thresholds:
        cfg = thresholds[metric_code]
        return cfg.get('green_max'), cfg.get('amber_max'), cfg.get('direction', 'higher_better')
    if metric_code in DEFAULT_THRESHOLDS:
        return DEFAULT_THRESHOLDS[metric_code]
    return None, None, 'higher_better'


def compute_health(kpis, thresholds=None):
    """
    Compute composite RAG + per-domain breakdown from a KPI bundle.

    ``kpis``       — the bundle dict (sections schedule/cost/risk/quality/resource/...).
    ``thresholds`` — optional {metric_code: {green_max, amber_max, direction}} (per company).

    Returns ``(composite_health, health_breakdown)`` where ``health_breakdown`` is
    ``{domain: 'green'|'amber'|'red'|None}``. Composite = worst-of the domains that
    produced a signal; 'green' when none did.
    """
    kpis = kpis or {}
    breakdown = {}
    worst = None
    for domain, (section, metric_key) in DOMAIN_METRIC.items():
        section_data = kpis.get(section) or {}
        value = section_data.get(metric_key) if isinstance(section_data, dict) else None
        green_max, amber_max, direction = _threshold_for(metric_key, thresholds)
        rag = rag_for_metric(value, green_max, amber_max, direction)
        breakdown[domain] = rag
        if rag is not None:
            rank = _RAG_RANK[rag]
            worst = rank if worst is None else max(worst, rank)
    composite = _RANK_RAG[worst] if worst is not None else 'green'
    return composite, breakdown
