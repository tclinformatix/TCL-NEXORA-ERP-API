"""
Risk scoring — pure functions over a probability/impact matrix configuration.

ORM-free so they unit-test in isolation like the scheduling/budget engines.
A *config* here is any object (a ``RiskMatrixConfig`` instance or a plain dict)
exposing ``probability_levels``, ``impact_levels``, ``scoring`` and the four
``threshold_*`` values. Levels are 1-based integers; each level entry may carry a
numeric ``value`` (e.g. a 0..1 probability weight) — when absent the level number
itself is used as the weight.

Scores are quantised to 3 dp to match the ``DecimalField(.., 3)`` columns
(``full_clean()`` rejects extra precision otherwise).
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')


def quantize_score(value):
    return Decimal(value if value is not None else 0).quantize(Q3, rounding=ROUND_HALF_UP)


def _attr(config, name, default=None):
    """Read ``name`` off a model instance or a dict-like config."""
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(name, default)
    return getattr(config, name, default)


def level_value(levels, level):
    """
    Resolve the numeric weight of ``level`` from a ``[{level, value, ...}]`` list.
    Falls back to the level number when no explicit ``value`` is configured.
    """
    if level is None:
        return Decimal('0')
    try:
        level_int = int(level)
    except (TypeError, ValueError):
        return Decimal('0')
    for entry in (levels or []):
        try:
            if int(entry.get('level')) == level_int and entry.get('value') is not None:
                return Decimal(str(entry.get('value')))
        except (TypeError, ValueError, AttributeError):
            continue
    return Decimal(level_int)


def score(probability_value, impact_value, method='multiplicative'):
    """Combine two numeric weights using the configured scoring method."""
    p = Decimal(str(probability_value if probability_value is not None else 0))
    i = Decimal(str(impact_value if impact_value is not None else 0))
    combined = (p + i) if method == 'additive' else (p * i)
    return quantize_score(combined)


def score_risk(probability_level, impact_level, config):
    """Inherent/raw score for a (probability_level, impact_level) pair via the config scales."""
    method = _attr(config, 'scoring', 'multiplicative')
    p_val = level_value(_attr(config, 'probability_levels', []), probability_level)
    i_val = level_value(_attr(config, 'impact_levels', []), impact_level)
    return score(p_val, i_val, method)


def residual_score(residual_probability_level, residual_impact_level, config,
                   fallback_probability_level=None, fallback_impact_level=None):
    """
    Post-response score. When residual levels are not yet set, fall back to the
    inherent levels (residual == inherent until a response lowers them).
    """
    p_level = residual_probability_level if residual_probability_level is not None else fallback_probability_level
    i_level = residual_impact_level if residual_impact_level is not None else fallback_impact_level
    return score_risk(p_level, i_level, config)


def bucket_priority(score_value, config):
    """
    Bucket a score into low/medium/high/critical using the config thresholds
    (inclusive lower bounds). Unconfigured (all-zero) thresholds → 'low'.
    """
    value = Decimal(str(score_value if score_value is not None else 0))
    t_low = Decimal(str(_attr(config, 'threshold_low', 0) or 0))
    t_med = Decimal(str(_attr(config, 'threshold_medium', 0) or 0))
    t_high = Decimal(str(_attr(config, 'threshold_high', 0) or 0))
    t_crit = Decimal(str(_attr(config, 'threshold_critical', 0) or 0))

    if t_crit and value >= t_crit:
        return 'critical'
    if t_high and value >= t_high:
        return 'high'
    if t_med and value >= t_med:
        return 'medium'
    # t_low is the floor; anything at/above it (or no thresholds set) is 'low'
    return 'low'
