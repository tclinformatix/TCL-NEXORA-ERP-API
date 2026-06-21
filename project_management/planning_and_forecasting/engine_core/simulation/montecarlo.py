"""
Monte-Carlo schedule simulation — pure computation (Monte-Carlo-ready architecture).

Each task carries a 3-point (optimistic/most-likely/pessimistic) working-day estimate
(``TaskEstimate``; defaulted from the planned duration when absent). For each of N
iterations a duration is sampled per task (PERT-beta / triangular / beta) and propagated
through the **CPM network** (reuses ``scheduling.cpm.compute_cpm``) to a project finish
date. The result is the finish-date distribution (P10/P50/P80/P90, mean, std-dev) and a
per-task **criticality index** (share of iterations the task lands on the critical path).

Deterministic under an injected RNG seed, so it is fully unit-testable. Runs as a Celery
task in production (never inline). No I/O.
"""

import math
import random
import statistics
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

from ..scheduling.cpm import TaskInput, DependencyInput as CpmDependency, compute_cpm


@dataclass
class SimTask:
    id: Any
    planned_duration_days: int = 1
    is_milestone: bool = False
    constraint_type: str = 'asap'
    constraint_date: Optional[date] = None
    optimistic_days: Optional[float] = None
    most_likely_days: Optional[float] = None
    pessimistic_days: Optional[float] = None


@dataclass
class SimulationResult:
    iterations: int
    p10_finish: Optional[date]
    p50_finish: Optional[date]
    p80_finish: Optional[date]
    p90_finish: Optional[date]
    mean_finish: Optional[date]
    std_dev_days: float
    critical_index: Dict[str, float] = field(default_factory=dict)


def _resolve_omp(t: SimTask):
    m = t.most_likely_days if t.most_likely_days is not None else float(t.planned_duration_days or 1)
    m = float(m or 1)
    o = float(t.optimistic_days) if t.optimistic_days is not None else round(m * 0.9, 3)
    p = float(t.pessimistic_days) if t.pessimistic_days is not None else round(m * 1.5, 3)
    return min(o, m), m, max(p, m)


def _sample(o, m, p, method, rng):
    if p <= o:
        return m
    if method == 'triangular':
        return rng.triangular(o, p, m)        # (low, high, mode)
    # pert_3point / beta — PERT-beta sampling
    alpha = 1 + 4 * (m - o) / (p - o)
    beta = 1 + 4 * (p - m) / (p - o)
    return o + rng.betavariate(alpha, beta) * (p - o)


def _percentile(sorted_ordinals: List[int], k: float) -> int:
    """Nearest-rank percentile over a sorted list of date ordinals."""
    n = len(sorted_ordinals)
    if n == 1:
        return sorted_ordinals[0]
    idx = max(0, min(n - 1, math.ceil(k / 100.0 * n) - 1))
    return sorted_ordinals[idx]


def run_simulation(sim_tasks, dependencies, resolved_calendar, project_start,
                   iterations=1000, method='pert_3point', seed=None) -> SimulationResult:
    """
    ``dependencies``: iterable of (predecessor_id, successor_id, dep_type, lag_days).
    Returns a ``SimulationResult``. ``seed`` makes the draw deterministic for tests.
    """
    rng = random.Random(seed)
    sim_tasks = list(sim_tasks)
    cpm_deps = [CpmDependency(p, s, dt, lag) for (p, s, dt, lag) in dependencies]

    finish_ordinals: List[int] = []
    crit_counts = {t.id: 0 for t in sim_tasks}

    for _ in range(max(1, iterations)):
        tinputs = []
        for t in sim_tasks:
            if t.is_milestone or (t.planned_duration_days or 0) <= 0:
                dur = 0
            else:
                o, m, p = _resolve_omp(t)
                dur = max(1, int(round(_sample(o, m, p, method, rng))))
            tinputs.append(TaskInput(
                id=t.id, duration_days=dur, is_milestone=t.is_milestone,
                constraint_type=t.constraint_type, constraint_date=t.constraint_date,
            ))
        res = compute_cpm(tinputs, cpm_deps, resolved_calendar, project_start=project_start)
        if res.project_finish:
            finish_ordinals.append(res.project_finish.toordinal())
        for tid, r in res.tasks.items():
            if r.is_critical:
                crit_counts[tid] += 1

    if not finish_ordinals:
        return SimulationResult(iterations, None, None, None, None, None, 0.0, {})

    ordered = sorted(finish_ordinals)
    n = len(ordered)
    mean_ord = sum(ordered) / n
    std = statistics.pstdev(ordered) if n > 1 else 0.0
    critical_index = {str(tid): round(c / iterations * 100, 2) for tid, c in crit_counts.items()}

    return SimulationResult(
        iterations=iterations,
        p10_finish=date.fromordinal(_percentile(ordered, 10)),
        p50_finish=date.fromordinal(_percentile(ordered, 50)),
        p80_finish=date.fromordinal(_percentile(ordered, 80)),
        p90_finish=date.fromordinal(_percentile(ordered, 90)),
        mean_finish=date.fromordinal(round(mean_ord)),
        std_dev_days=round(std, 3),
        critical_index=critical_index,
    )
