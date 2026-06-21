"""
Resource recommendation engine (Phase 2 · Part 4).

Pure ranking over candidate DTOs behind a ``RecommendationStrategy`` interface so
a statistical heuristic can be swapped for an ML model (Phase 10) without
touching the service or schema. ``recommend_resources`` is the convenience entry
point used by the service; it delegates to the active strategy.

Heuristic score (0–1) = weighted blend of:
    availability fit  — free hours vs required hours
    skill fit         — proficiency (0–1); 1.0 when no skill is required
    cost fit          — cheaper is better (inverse, normalised across candidates)
    location fit      — 1.0 when the resource's home location matches the target
"""

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional


def _q4(value) -> Decimal:
    return Decimal(value).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)


DEFAULT_WEIGHTS = {'availability': Decimal('0.40'), 'skill': Decimal('0.30'),
                   'cost': Decimal('0.20'), 'location': Decimal('0.10')}


@dataclass
class CandidateDTO:
    resource_id: str
    name: str
    free_hours: Decimal = Decimal('0')
    required_hours: Decimal = Decimal('0')
    skill_score: Decimal = Decimal('1')     # 0..1 (1 when no skill required)
    cost_rate: Decimal = Decimal('0')       # hourly
    same_location: bool = False


@dataclass
class RecommendationDTO:
    resource_id: str
    name: str
    score: Decimal
    rationale: dict = field(default_factory=dict)


class RecommendationStrategy:
    """Interface — implement ``rank`` to return RecommendationDTOs, best first."""
    name = 'base'

    def rank(self, candidates: List[CandidateDTO], weights=None) -> List[RecommendationDTO]:
        raise NotImplementedError


class HeuristicStrategy(RecommendationStrategy):
    name = 'heuristic'

    def rank(self, candidates: List[CandidateDTO], weights=None) -> List[RecommendationDTO]:
        if not candidates:
            return []
        w = weights or DEFAULT_WEIGHTS
        max_cost = max((Decimal(c.cost_rate) for c in candidates), default=Decimal('0'))

        out = []
        for c in candidates:
            # availability fit: free vs required (capped at 1); if no requirement, reward free>0
            if c.required_hours and Decimal(c.required_hours) > 0:
                avail_fit = min(Decimal('1'), Decimal(c.free_hours) / Decimal(c.required_hours))
            else:
                avail_fit = Decimal('1') if Decimal(c.free_hours) > 0 else Decimal('0')
            avail_fit = max(Decimal('0'), avail_fit)

            skill_fit = max(Decimal('0'), min(Decimal('1'), Decimal(c.skill_score)))
            cost_fit = (Decimal('1') - Decimal(c.cost_rate) / max_cost) if max_cost > 0 else Decimal('1')
            loc_fit = Decimal('1') if c.same_location else Decimal('0')

            score = (w['availability'] * avail_fit + w['skill'] * skill_fit
                     + w['cost'] * cost_fit + w['location'] * loc_fit)
            out.append(RecommendationDTO(
                resource_id=c.resource_id, name=c.name, score=_q4(score),
                rationale={'availability_fit': float(_q4(avail_fit)),
                           'skill_fit': float(_q4(skill_fit)),
                           'cost_fit': float(_q4(cost_fit)),
                           'location_fit': float(loc_fit),
                           'free_hours': float(c.free_hours),
                           'required_hours': float(c.required_hours),
                           'cost_rate': float(c.cost_rate)}))
        out.sort(key=lambda r: r.score, reverse=True)
        return out


_STRATEGIES = {'heuristic': HeuristicStrategy()}


def get_strategy(name: str = 'heuristic') -> RecommendationStrategy:
    """Active strategy by name (Phase 10 registers ML strategies here)."""
    return _STRATEGIES.get(name, _STRATEGIES['heuristic'])


def recommend_resources(candidates: List[CandidateDTO], weights=None,
                        strategy: str = 'heuristic') -> List[RecommendationDTO]:
    return get_strategy(strategy).rank(candidates, weights)
