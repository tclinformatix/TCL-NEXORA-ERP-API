"""
Resource levelling / smoothing helpers (Phase 2 · Part 4).

Pure functions over load DTOs. ``level_resources`` looks at per-resource daily
load (demand vs available hours) and proposes ``level`` actions for the
overloaded days — the candidate days a soft booking could shift into within the
window. Real float-aware levelling coordinates with the Phase 4 CPM engine; this
provides the deterministic, unit-testable baseline.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, List


@dataclass
class LevelSuggestionDTO:
    resource_id: str
    overloaded_days: List[str] = field(default_factory=list)
    slack_days: List[str] = field(default_factory=list)
    moveable_hours: Decimal = Decimal('0')


def level_resources(load_by_resource: Dict[str, Dict[date, tuple]]) -> List[LevelSuggestionDTO]:
    """
    ``load_by_resource`` maps resource_id -> {date: (available_hours, demand_hours)}.
    For each resource, identify overloaded days (demand > available) and days with
    spare capacity (slack) that work could be smoothed into.
    """
    suggestions = []
    for resource_id, by_date in load_by_resource.items():
        overloaded, slack = [], []
        moveable = Decimal('0')
        for d, (avail, demand) in sorted(by_date.items()):
            avail, demand = Decimal(avail), Decimal(demand)
            if demand > avail:
                overloaded.append(d.isoformat())
                moveable += (demand - avail)
            elif avail > demand:
                slack.append(d.isoformat())
        if overloaded:
            suggestions.append(LevelSuggestionDTO(
                resource_id=resource_id, overloaded_days=overloaded,
                slack_days=slack, moveable_hours=moveable))
    return suggestions
