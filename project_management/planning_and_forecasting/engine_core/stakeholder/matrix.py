"""
Stakeholder influence/interest analysis — pure functions.

No I/O / no mutation. Operates over an iterable of stakeholder-like objects
(``Stakeholder`` instances or dicts exposing the same attributes), so the calling
service supplies the queryset and persists/returns the resulting DTOs. Reused by
dashboards/reports (Phases 8/9) so the quadrant grid is computed in exactly one place.

The influence × interest grid maps to the classic stakeholder quadrants:

                 interest →
                 low              high
    influence  ┌──────────────┬──────────────┐
       high    │ keep_satisfied│ manage_closely│
               ├──────────────┼──────────────┤
       low     │   monitor     │ keep_informed │
               └──────────────┴──────────────┘
"""

# Ordinal ranks for influence/interest and engagement so gaps are computable.
_LEVEL_RANK = {'low': 1, 'medium': 2, 'high': 3}
_ENGAGEMENT_RANK = {
    'unaware': 1, 'resistant': 2, 'neutral': 3, 'supportive': 4, 'leading': 5,
}

QUADRANTS = ('manage_closely', 'keep_satisfied', 'keep_informed', 'monitor')


def _get(stakeholder, name, default=None):
    if isinstance(stakeholder, dict):
        return stakeholder.get(name, default)
    return getattr(stakeholder, name, default)


def _is_high(level):
    """Treat 'high' (rank 3) as the high half; low/medium fall to the low half."""
    return _LEVEL_RANK.get(level, 1) >= 3


def derive_quadrant(influence, interest):
    """
    Map influence × interest to an engagement quadrant.

    high influence + high interest → manage_closely
    high influence + low  interest → keep_satisfied
    low  influence + high interest → keep_informed
    low  influence + low  interest → monitor
    """
    high_influence = _is_high(influence)
    high_interest = _is_high(interest)
    if high_influence and high_interest:
        return 'manage_closely'
    if high_influence and not high_interest:
        return 'keep_satisfied'
    if not high_influence and high_interest:
        return 'keep_informed'
    return 'monitor'


def engagement_gap(current, desired):
    """
    Signed gap = rank(desired) − rank(current). Positive means the stakeholder
    needs to be moved *up* the engagement ladder (a strategy action); zero/negative
    means they are already at or beyond the desired level.
    """
    return _ENGAGEMENT_RANK.get(desired, 3) - _ENGAGEMENT_RANK.get(current, 3)


def build_interest_matrix(stakeholders):
    """
    Aggregate stakeholders into the 2×2 influence/interest grid plus an engagement
    summary. Returns a JSON-serialisable DTO:

        {
          "total": int,
          "quadrants": {
              "manage_closely": {"count": int, "stakeholder_ids": [...]},
              ...
          },
          "engagement": {
              "with_gap": int,          # count needing to move up (gap > 0)
              "aligned": int,           # count at/above desired (gap <= 0)
              "average_gap": float,
          }
        }
    """
    quadrants = {q: {'count': 0, 'stakeholder_ids': []} for q in QUADRANTS}
    total = 0
    gaps = []

    for s in stakeholders:
        total += 1
        # Prefer the stored quadrant; fall back to a fresh derivation.
        quadrant = _get(s, 'quadrant') or derive_quadrant(_get(s, 'influence'), _get(s, 'interest'))
        if quadrant not in quadrants:
            quadrant = derive_quadrant(_get(s, 'influence'), _get(s, 'interest'))
        sid = _get(s, 'id') or _get(s, 'pk')
        quadrants[quadrant]['count'] += 1
        if sid is not None:
            quadrants[quadrant]['stakeholder_ids'].append(str(sid))
        gaps.append(engagement_gap(_get(s, 'engagement_current'), _get(s, 'engagement_desired')))

    with_gap = sum(1 for g in gaps if g > 0)
    aligned = sum(1 for g in gaps if g <= 0)
    average_gap = round(sum(gaps) / len(gaps), 3) if gaps else 0.0

    return {
        'total': total,
        'quadrants': quadrants,
        'engagement': {
            'with_gap': with_gap,
            'aligned': aligned,
            'average_gap': average_gap,
        },
    }
