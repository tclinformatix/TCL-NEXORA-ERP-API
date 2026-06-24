"""
Pure defect state-machine (no ORM, no Django).

Defines the allowed status transitions for a ``Defect`` and a validator. Kept
table-driven and side-effect-free so it is unit-testable and reusable.

Lifecycle:
    open ─► assigned ─► in_progress ─► fixed ─► verified ─► closed
      │         │            │           │         │
      └─────────┴────────────┴───────────┴─────────┴──► rejected
    fixed/verified/closed ─► reopened ─► assigned/in_progress
"""

# Map of status -> set of statuses it may transition to.
ALLOWED_TRANSITIONS = {
    'open':        {'assigned', 'in_progress', 'rejected'},
    'assigned':    {'in_progress', 'fixed', 'rejected', 'open'},
    'in_progress': {'fixed', 'rejected', 'assigned'},
    'fixed':       {'verified', 'reopened', 'rejected'},
    'verified':    {'closed', 'reopened'},
    'closed':      {'reopened'},
    'rejected':    {'reopened', 'open'},
    'reopened':    {'assigned', 'in_progress', 'rejected'},
}

# Terminal-ish states that mark a defect as resolved (sets resolved_date).
RESOLVED_STATUSES = frozenset({'verified', 'closed'})

# Statuses that count as "open" for KPI / WIP purposes.
OPEN_STATUSES = frozenset({'open', 'assigned', 'in_progress', 'fixed', 'reopened'})


def can_transition(from_status, to_status):
    """True when ``from_status`` → ``to_status`` is an allowed move (no-op allowed)."""
    if from_status == to_status:
        return True
    return to_status in ALLOWED_TRANSITIONS.get(from_status, set())


def validate_transition(from_status, to_status):
    """
    Return the target status if the move is legal, else raise ``ValueError``.
    Caller (DefectUtils) translates the ValueError to an HTTP 400.
    """
    if to_status not in ALLOWED_TRANSITIONS:
        raise ValueError(f"Unknown defect status '{to_status}'.")
    if not can_transition(from_status, to_status):
        allowed = ", ".join(sorted(ALLOWED_TRANSITIONS.get(from_status, set()))) or "(none)"
        raise ValueError(
            f"Cannot move a defect from '{from_status}' to '{to_status}'. Allowed: {allowed}.")
    return to_status
