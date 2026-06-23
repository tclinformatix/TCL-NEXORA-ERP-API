"""
Pure checklist scoring (no ORM, no Django).

Given the checklist's items (each with a weight + mandatory flag) and the per-item
pass/fail outcomes of a run, compute the weighted score and overall run result:

- ``fail``        — any *mandatory* item failed.
- ``pass``        — every answered item passed.
- ``conditional`` — only non-mandatory items failed.

Score = weighted % of passed weight over answered weight (0–100, rounded to 2dp).
Operates over dicts/instances so it is unit-testable without a DB.
"""

from decimal import Decimal, ROUND_HALF_UP

_HUNDRED = Decimal('100')


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _dec(value, default='1'):
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def score_run(items, outcomes):
    """
    ``items``    — iterable of {id, weight, mandatory}.
    ``outcomes`` — dict {item_id (str): passed (bool)} for answered items.

    Returns {score, result, answered, passed_count, failed_items, mandatory_failed}.
    """
    answered_weight = Decimal('0')
    passed_weight = Decimal('0')
    answered = 0
    passed_count = 0
    failed_items = []
    mandatory_failed = []

    for item in items:
        item_id = str(_get(item, 'id'))
        if item_id not in outcomes:
            continue
        answered += 1
        weight = _dec(_get(item, 'weight', 1))
        answered_weight += weight
        if outcomes[item_id]:
            passed_weight += weight
            passed_count += 1
        else:
            failed_items.append(item_id)
            if bool(_get(item, 'mandatory', True)):
                mandatory_failed.append(item_id)

    if answered_weight > 0:
        score = (passed_weight / answered_weight * _HUNDRED).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    else:
        score = Decimal('0.00')

    if mandatory_failed:
        result = 'fail'
    elif failed_items:
        result = 'conditional'
    else:
        result = 'pass'

    return {
        'score': score,
        'result': result,
        'answered': answered,
        'passed_count': passed_count,
        'failed_items': failed_items,
        'mandatory_failed': mandatory_failed,
    }
