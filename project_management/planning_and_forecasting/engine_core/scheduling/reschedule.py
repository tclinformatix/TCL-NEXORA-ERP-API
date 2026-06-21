"""
Auto-reschedule — pure forward-only rescheduler over the task/dependency graph.

Two modes:
    keep_logic           — recompute downstream dates from dependencies + calendars
                           + the data date, pinning actuals; constraint-aware.
    resource_constrained — additionally **level** within resource availability: a
                           task is deferred until a contiguous window exists in which
                           all of its (hard-booked) resources are free (greedy serial).

Pure DTO-in / DTO-out — the service supplies the data date, the resource map and the
per-resource blackout dates (from Phase 2 ``ResourceAvailability``), and persists the
diff. No I/O.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING
from typing import Any, Dict, List, Optional, Set

from .calendar_math import (
    ResolvedCalendar, default_resolved_calendar,
    add_working_days, next_working_day, working_days_between, working_days_in_range,
)


@dataclass
class RescheduleTask:
    id: Any
    duration_days: int = 1
    is_milestone: bool = False
    constraint_type: str = 'asap'
    constraint_date: Optional[date] = None
    progress: float = 0.0                  # 0..1
    actual_start: Optional[date] = None
    actual_end: Optional[date] = None
    planned_start: Optional[date] = None
    planned_end: Optional[date] = None


@dataclass
class DependencyInput:
    predecessor_id: Any
    successor_id: Any
    dependency_type: str = 'FS'
    lag_days: int = 0


@dataclass
class RescheduleChange:
    id: Any
    old_start: Optional[date]
    old_end: Optional[date]
    new_start: Optional[date]
    new_end: Optional[date]

    @property
    def moved(self) -> bool:
        return self.new_start != self.old_start or self.new_end != self.old_end


def _ceil(x) -> int:
    return int(Decimal(str(x)).to_integral_value(rounding=ROUND_CEILING))


def _remaining_duration(t: RescheduleTask) -> int:
    if t.is_milestone or t.duration_days <= 0:
        return 0
    if t.actual_end:
        return 0
    if t.progress and t.progress > 0:
        return max(1, _ceil(t.duration_days * (1.0 - min(t.progress, 1.0))))
    return t.duration_days


def _finish_from(start: date, dur: int, cal: ResolvedCalendar) -> date:
    return start if dur <= 0 else add_working_days(start, dur - 1, cal)


def _topo(task_ids, deps):
    from collections import defaultdict, deque
    indeg = {t: 0 for t in task_ids}
    adj = defaultdict(list)
    for d in deps:
        if d.predecessor_id in indeg and d.successor_id in indeg:
            adj[d.predecessor_id].append(d.successor_id)
            indeg[d.successor_id] += 1
    q = deque([t for t in task_ids if indeg[t] == 0])
    order = []
    while q:
        n = q.popleft()
        order.append(n)
        for s in adj[n]:
            indeg[s] -= 1
            if indeg[s] == 0:
                q.append(s)
    if len(order) != len(task_ids):
        seen = set(order)
        order.extend(t for t in task_ids if t not in seen)
    return order


def _apply_start_constraint(start, t, cal):
    c, cdate = t.constraint_type, t.constraint_date
    if not cdate:
        return start
    if c == 'mso':
        return next_working_day(cdate, cal)
    if c == 'snet':
        return max(start, next_working_day(cdate, cal))
    return start


def reschedule(tasks, dependencies, resolved_calendar=None, data_date=None,
               mode='keep_logic', resources_by_task=None, busy_by_resource=None) -> Dict[Any, RescheduleChange]:
    """Return {task_id: RescheduleChange}. ``data_date`` defaults to today."""
    cal = resolved_calendar or default_resolved_calendar()
    tasks = list(tasks)
    by_id = {t.id: t for t in tasks}
    if data_date is None:
        from django.utils.timezone import now
        data_date = now().date()
    data_date = next_working_day(data_date, cal)
    resources_by_task = resources_by_task or {}
    # working copy of blackout dates so newly-placed tasks reserve their resources
    busy: Dict[Any, Set[date]] = {r: set(v) for r, v in (busy_by_resource or {}).items()}

    preds_by_succ = {t.id: [] for t in tasks}
    for d in dependencies:
        if d.predecessor_id in by_id and d.successor_id in by_id:
            preds_by_succ[d.successor_id].append(d)

    order = _topo(list(by_id.keys()), dependencies)
    ns: Dict[Any, date] = {}
    ne: Dict[Any, date] = {}

    for tid in order:
        t = by_id[tid]
        if t.actual_end:                       # completed — fixed
            ns[tid] = t.actual_start or t.actual_end
            ne[tid] = t.actual_end
            continue

        dur = _remaining_duration(t)
        cands = [data_date]
        for dep in preds_by_succ[tid]:
            p = dep.predecessor_id
            if dep.dependency_type == 'SS':
                cands.append(add_working_days(ns[p], dep.lag_days, cal))
            else:                              # FS / FF / SF -> treat off predecessor finish
                cands.append(add_working_days(ne[p], 1 + dep.lag_days, cal))
        start = next_working_day(max(cands), cal)
        start = _apply_start_constraint(start, t, cal)

        in_progress = bool(t.actual_start) and not t.actual_end
        if in_progress:
            start = max(start, next_working_day(t.actual_start, cal))

        # resource-constrained: defer until the window is free for all the task's resources
        res_ids = resources_by_task.get(tid, []) if mode == 'resource_constrained' else []
        if res_ids and dur > 0:
            guard = 0
            while True:
                finish = _finish_from(start, dur, cal)
                window = list(working_days_in_range(start, finish, cal))
                clash = any(d in busy.get(r, set()) for r in res_ids for d in window)
                if not clash:
                    break
                start = next_working_day(start + timedelta(days=1), cal)
                guard += 1
                if guard > 3660:
                    break
            for r in res_ids:
                busy.setdefault(r, set()).update(window)

        finish = _finish_from(start, dur, cal)
        # an in-progress task keeps its actual_start as the bar start
        ns[tid] = t.actual_start if in_progress else start
        ne[tid] = finish

    return {
        tid: RescheduleChange(
            id=tid, old_start=by_id[tid].planned_start, old_end=by_id[tid].planned_end,
            new_start=ns[tid], new_end=ne[tid],
        )
        for tid in by_id
    }
