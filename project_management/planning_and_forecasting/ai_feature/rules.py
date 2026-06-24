"""
Phase 10 · Chunk 5 — early-warning rule evaluation (pure).

An ``AIAlertRule.condition`` is evaluated against a prediction's value map. A
condition is either a single comparison ``{metric, op, value}`` or
``{all: [..]}`` / ``{any: [..]}`` of comparisons. Pure + defensive: an unreadable
metric or operator yields ``False`` (never raises), so a bad rule can't break the
prediction pipeline.
"""

import operator

_OPS = {
    '>': operator.gt, '>=': operator.ge, '<': operator.lt, '<=': operator.le,
    '==': operator.eq, '!=': operator.ne, 'eq': operator.eq, 'ne': operator.ne,
    'gt': operator.gt, 'ge': operator.ge, 'lt': operator.lt, 'le': operator.le,
}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _compare(metric_value, op, target):
    fn = _OPS.get(op)
    if fn is None:
        return False
    # Numeric comparison when both sides are numbers; else string equality only.
    mv, tv = _num(metric_value), _num(target)
    if mv is not None and tv is not None:
        return bool(fn(mv, tv))
    if op in ('==', 'eq', '!=', 'ne'):
        return bool(fn(str(metric_value), str(target)))
    return False


def _eval_one(cond, values):
    metric = cond.get('metric')
    op = cond.get('op', '>')
    target = cond.get('value')
    if metric is None:
        return False
    return _compare(values.get(metric), op, target)


def evaluate_condition(condition, values):
    """
    Return True if ``condition`` holds over ``values`` (a flat metric→value dict).
    Supports a single ``{metric,op,value}`` or ``{all:[...]}`` / ``{any:[...]}``.
    """
    if not condition or not isinstance(condition, dict):
        return False
    if 'all' in condition:
        clauses = condition.get('all') or []
        return bool(clauses) and all(_eval_one(c, values) for c in clauses)
    if 'any' in condition:
        clauses = condition.get('any') or []
        return any(_eval_one(c, values) for c in clauses)
    return _eval_one(condition, values)


def prediction_values(prediction):
    """Flatten a prediction into the metric map a condition reads."""
    values = dict(prediction.predicted_value or {})
    if prediction.confidence is not None:
        values.setdefault('confidence', float(prediction.confidence))
    return values
