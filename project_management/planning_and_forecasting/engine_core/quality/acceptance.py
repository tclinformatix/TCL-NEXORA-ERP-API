"""
Pure acceptance-gate logic (no ORM, no Django).

``acceptance_gate`` decides whether a planning entity (Deliverable / ScopeItem /
ScheduleTask / Milestone) may be *accepted* given its acceptance criteria: every
*mandatory* criterion must be ``met`` (a ``waived`` mandatory criterion also
clears the gate; ``pending``/``not_met`` mandatory criteria block it).

Operates over an iterable of criteria that may be model instances *or* plain
dicts (so it is unit-testable without a DB), mirroring the ORM-free style of
``engine_core.risk_scoring.analytics`` and ``engine_core.stakeholder.matrix``.
"""

# Mandatory criterion states that satisfy the gate.
_CLEARING_STATUSES = frozenset({'met', 'waived'})


def _get(obj, key, default=None):
    """Read ``key`` from a dict or an attribute from a model instance."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def acceptance_gate(criteria):
    """
    Evaluate the acceptance gate over an iterable of criteria.

    Returns a dict:
        {
          'passed': bool,                 # True when all mandatory criteria clear
          'total': int,                   # all criteria considered
          'mandatory_total': int,
          'mandatory_met': int,           # mandatory in a clearing status (met/waived)
          'unmet_mandatory': [str, ...],  # criterion text of blocking criteria
          'blocking_count': int,
        }

    No criteria ⇒ ``passed = True`` (nothing to gate).
    """
    total = 0
    mandatory_total = 0
    mandatory_met = 0
    unmet = []

    for c in criteria:
        total += 1
        if not bool(_get(c, 'mandatory', True)):
            continue
        mandatory_total += 1
        status = _get(c, 'status', 'pending')
        if status in _CLEARING_STATUSES:
            mandatory_met += 1
        else:
            text = _get(c, 'criterion') or _get(c, 'metric') or str(_get(c, 'id', ''))
            unmet.append(str(text))

    return {
        'passed': len(unmet) == 0,
        'total': total,
        'mandatory_total': mandatory_total,
        'mandatory_met': mandatory_met,
        'unmet_mandatory': unmet,
        'blocking_count': len(unmet),
    }
