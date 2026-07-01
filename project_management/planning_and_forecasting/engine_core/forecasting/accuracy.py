"""
Accuracy & drift — pure backtesting math (SDD §6.5).

When actuals materialise (a label on the feeding ``FeatureVector``), compare the
prediction's primary value against the actual → an ``error_metric``
(abs_error / pct_error / hit, plus brier for probabilities). Aggregating these per
model registry gives a hit-rate / MAE the drift check watches. Pure + defensive —
unreadable values yield a null metric, never an exception.
"""

from datetime import date

# The primary comparable metric per target (key into predicted_value / actual_value).
PRIMARY_METRIC = {
    'completion_date': 'date',
    'overrun_prob': 'probability',
    'resource_shortage': 'severity',
    'procurement_delay': 'expected_delay_days',
    'cashflow': 'projected_net',
    'risk_score': 'risk_score',
    'burn_rate': 'velocity',
    'defect_rate': 'open_defects',
    'productivity': 'productivity_index',
}

DATE_TOLERANCE_DAYS = 5
PCT_HIT_THRESHOLD = 20.0      # numeric prediction "hit" if within 20%


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _actual(actual_value, key):
    """Pull the comparable actual from the label dict (by metric key, else 'actual'/'value')."""
    if not isinstance(actual_value, dict):
        return actual_value
    for k in (key, 'actual', 'value'):
        if k in actual_value and actual_value[k] is not None:
            return actual_value[k]
    return None


def compute_error(target, predicted_value, actual_value):
    """Return an ``error_metric`` dict for one prediction vs its actual."""
    key = PRIMARY_METRIC.get(target, 'value')
    predicted_value = predicted_value or {}
    pred = predicted_value.get(key)
    actual = _actual(actual_value, key)
    metric = {'metric': key, 'abs_error': None, 'pct_error': None, 'hit': None}

    if pred is None or actual is None:
        return metric

    if key == 'date':
        try:
            pd = date.fromisoformat(pred) if isinstance(pred, str) else pred
            ad = date.fromisoformat(actual) if isinstance(actual, str) else actual
            days = abs((pd - ad).days)
            metric.update(abs_error=days, hit=days <= DATE_TOLERANCE_DAYS)
        except (TypeError, ValueError):
            pass
        return metric

    if key == 'probability':
        p, a = _num(pred), _num(actual)
        if p is not None and a is not None:
            metric.update(abs_error=round(abs(p - a), 4), brier=round((p - a) ** 2, 4),
                          hit=(p >= 0.5) == (a >= 0.5))
        return metric

    if key == 'severity':  # categorical
        metric.update(hit=str(pred) == str(actual))
        return metric

    # numeric targets
    p, a = _num(pred), _num(actual)
    if p is not None and a is not None:
        abs_err = abs(p - a)
        pct = round(abs_err / abs(a) * 100, 2) if a != 0 else None
        metric.update(abs_error=round(abs_err, 4), pct_error=pct,
                      hit=(pct is not None and pct <= PCT_HIT_THRESHOLD))
    return metric


def aggregate_metrics(error_metrics):
    """Roll a list of ``error_metric`` dicts into {n, hit_rate, mae} for a registry."""
    n = len(error_metrics)
    if not n:
        return {'n': 0, 'hit_rate': None, 'mae': None}
    hits = [m.get('hit') for m in error_metrics if m.get('hit') is not None]
    errs = [m.get('abs_error') for m in error_metrics if m.get('abs_error') is not None]
    hit_rate = round(sum(1 for h in hits if h) / len(hits), 4) if hits else None
    mae = round(sum(errs) / len(errs), 4) if errs else None
    return {'n': n, 'hit_rate': hit_rate, 'mae': mae}


def is_drift(aggregate, min_samples=5, hit_rate_floor=0.5):
    """Drift when we have enough samples and the hit-rate has fallen below the floor."""
    if not aggregate or (aggregate.get('n') or 0) < min_samples:
        return False
    hr = aggregate.get('hit_rate')
    return hr is not None and hr < hit_rate_floor
