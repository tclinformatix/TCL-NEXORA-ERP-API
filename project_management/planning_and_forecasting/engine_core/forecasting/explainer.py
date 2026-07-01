"""
Explainability — shared by every forecast strategy (SDD §5).

Explainability is mandatory, not bolted-on: every ``Prediction.explanation`` (and
``Insight.drivers``) carries top **drivers** (direction + impact), a plain-language
**narrative**, **confidence**, **bounds**, and **data freshness/coverage** (which
inputs were stale or missing). Pure functions — no I/O — so they are reused
unchanged by statistical strategies now and ML strategies later (SHAP-style
attributions populate the same ``drivers`` shape).
"""


def driver(factor, value, direction, impact):
    """One explanation driver. ``direction`` ∈ {up, down, neutral}; ``impact`` is a
    short human phrase (e.g. 'pushes finish later')."""
    return {'factor': factor, 'value': value, 'direction': direction, 'impact': impact}


def coverage_of(features):
    """The ``_coverage`` block the FeatureBuilder attached (or an empty default)."""
    return (features or {}).get('_coverage') or {'present': [], 'missing': [], 'coverage_pct': None}


def scale_confidence(base, coverage):
    """
    Lower a strategy's nominal confidence by data coverage so sparse inputs are never
    over-trusted. Full coverage keeps ``base``; zero coverage halves it.
    """
    pct = coverage.get('coverage_pct')
    if pct is None:
        return round(float(base), 3)
    factor = 0.5 + 0.5 * (float(pct) / 100.0)
    return round(float(base) * factor, 3)


def compose_narrative(headline, drivers, confidence, coverage):
    parts = [headline.rstrip('.') + '.']
    if drivers:
        ds = "; ".join(f"{d['factor']}={d['value']} ({d['impact']})" for d in drivers[:4])
        parts.append(f"Key drivers: {ds}.")
    missing = coverage.get('missing') or []
    if missing:
        parts.append(f"Confidence reduced — missing inputs: {', '.join(missing[:5])}.")
    parts.append(f"Confidence {confidence}.")
    return " ".join(parts)


def build_explanation(headline, drivers, confidence, coverage, bounds=None):
    """Assemble the canonical ``explanation`` payload stored on every Prediction."""
    return {
        'narrative': compose_narrative(headline, drivers, confidence, coverage),
        'drivers': drivers,
        'confidence': confidence,
        'bounds': bounds or {},
        'coverage': {
            'present': coverage.get('present', []),
            'missing': coverage.get('missing', []),
            'coverage_pct': coverage.get('coverage_pct'),
        },
    }
