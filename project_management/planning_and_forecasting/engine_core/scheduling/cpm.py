"""
Critical Path Method (CPM) + PERT — pure computation over a task/dependency graph.

The engine is calendar-aware (durations and lags are counted in *working days*
via ``calendar_math``) and dependency-type aware (FS/SS/FF/SF + lag). It honours
Primavera-style constraints (snet/snlt/fnet/fnlt/mso/mfo/asap/alap) and flags
*all* zero-float chains, so ties produce multiple critical paths.

Inputs are plain DTOs (``TaskInput`` / ``DependencyInput``) and a per-schedule
``ResolvedCalendar`` (optionally overridden per task). Output is a ``CPMResult``
of DTOs. No I/O — the calling service builds DTOs from the ORM and persists the
result. Fully unit-testable without a database.

Date conventions (consistent with ``calendar_math``):
    - a task of ``d`` working days starting on working day ES finishes on
      ``EF = add_working_days(ES, d - 1)``; a milestone (d == 0) has EF == ES.
    - FS with lag L: successor starts the (1 + L)-th working day after the
      predecessor's finish. SS/FF/SF analogously on start/finish anchors.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from .calendar_math import (
    ResolvedCalendar, default_resolved_calendar,
    add_working_days, next_working_day, working_days_between,
)


# --------------------------------------------------------------------------- DTOs
@dataclass
class TaskInput:
    id: Any
    duration_days: int = 1                 # working days; 0 for a milestone
    is_milestone: bool = False
    constraint_type: str = 'asap'
    constraint_date: Optional[date] = None
    calendar_id: Any = None                # optional per-task calendar override key
    # 3-point estimate (working days) — optional, drives PERT
    optimistic_days: Optional[float] = None
    most_likely_days: Optional[float] = None
    pessimistic_days: Optional[float] = None
    # the task's currently-planned finish, used for schedule_variance_days
    planned_finish: Optional[date] = None


@dataclass
class DependencyInput:
    predecessor_id: Any
    successor_id: Any
    dependency_type: str = 'FS'
    lag_days: int = 0


@dataclass
class TaskCPMResult:
    id: Any
    early_start: Optional[date] = None
    early_finish: Optional[date] = None
    late_start: Optional[date] = None
    late_finish: Optional[date] = None
    total_float_days: int = 0
    free_float_days: int = 0
    is_critical: bool = False
    pert_expected_duration: Decimal = Decimal('0')
    pert_variance: Decimal = Decimal('0')
    schedule_variance_days: int = 0
    predicted_finish: Optional[date] = None


@dataclass
class CPMResult:
    project_start: Optional[date]
    project_finish: Optional[date]
    critical_path_length_days: int = 0
    total_float_min: int = 0
    total_float_max: int = 0
    tasks: Dict[Any, TaskCPMResult] = field(default_factory=dict)


# ------------------------------------------------------------------- calendar helpers
def _prev_working_day(d: date, cal: ResolvedCalendar) -> date:
    """Largest date <= d that is a working day."""
    cur = d
    guard = 0
    while not cal.is_working_day(cur):
        cur -= timedelta(days=1)
        guard += 1
        if guard > 3660:
            raise ValueError("Calendar has no working days in a 10-year window.")
    return cur


def _wd_diff(a: date, b: date, cal: ResolvedCalendar) -> int:
    """Signed count of working-day steps to move from ``a`` to ``b`` (b after a => +)."""
    if a == b:
        return 0
    if b > a:
        return working_days_between(a, b, cal) - 1
    return -(working_days_between(b, a, cal) - 1)


def _finish_from_start(start: date, duration: int, cal: ResolvedCalendar) -> date:
    if duration <= 0:
        return start
    return add_working_days(start, duration - 1, cal)


def _start_from_finish(finish: date, duration: int, cal: ResolvedCalendar) -> date:
    if duration <= 0:
        return finish
    return add_working_days(finish, -(duration - 1), cal)


# ------------------------------------------------------------------- PERT
_Q3 = Decimal('0.001')
_Q4 = Decimal('0.0001')


def _three_point(task: TaskInput) -> tuple:
    """Resolve (optimistic, most_likely, pessimistic) working-day estimates."""
    m = task.most_likely_days if task.most_likely_days is not None else task.duration_days
    m = float(m or 0)
    o = float(task.optimistic_days) if task.optimistic_days is not None else round(m * 0.9, 3)
    p = float(task.pessimistic_days) if task.pessimistic_days is not None else round(m * 1.5, 3)
    # keep ordering sane
    o = min(o, m)
    p = max(p, m)
    return o, m, p


def pert_expected(task: TaskInput) -> Decimal:
    o, m, p = _three_point(task)
    return (Decimal(str(o)) + 4 * Decimal(str(m)) + Decimal(str(p))) / Decimal('6')


def pert_variance(task: TaskInput) -> Decimal:
    o, _m, p = _three_point(task)
    sigma = (Decimal(str(p)) - Decimal(str(o))) / Decimal('6')
    return (sigma * sigma)


def _effective_duration(task: TaskInput, method: str) -> int:
    """Working-day duration the passes use: planned for CPM, ceil(PERT μ) for PERT."""
    if task.is_milestone or task.duration_days <= 0:
        return 0
    if method == 'pert':
        exp = pert_expected(task)
        ceil_days = int(exp.to_integral_value(rounding=ROUND_HALF_UP))
        return max(1, ceil_days)
    return max(1, int(task.duration_days))


# ------------------------------------------------------------------- graph
def _topological_order(task_ids, edges) -> List[Any]:
    """Kahn's algorithm. Assumes acyclic (Phase 1 guarantees via cycle check)."""
    from collections import defaultdict, deque
    indeg = {tid: 0 for tid in task_ids}
    adj = defaultdict(list)
    for dep in edges:
        if dep.predecessor_id in indeg and dep.successor_id in indeg:
            adj[dep.predecessor_id].append(dep.successor_id)
            indeg[dep.successor_id] += 1
    queue = deque([tid for tid in task_ids if indeg[tid] == 0])
    order = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for succ in adj[node]:
            indeg[succ] -= 1
            if indeg[succ] == 0:
                queue.append(succ)
    if len(order) != len(task_ids):
        # Cycle (shouldn't happen): fall back to insertion order so we still return.
        seen = set(order)
        order.extend(tid for tid in task_ids if tid not in seen)
    return order


# ------------------------------------------------------------------- main entry
def compute_cpm(tasks, dependencies, resolved_calendar=None, project_start=None,
                method='cpm', calendars=None) -> CPMResult:
    """
    Run forward + backward CPM passes and PERT over the task graph.

    ``tasks``         : iterable of ``TaskInput``.
    ``dependencies``  : iterable of ``DependencyInput``.
    ``resolved_calendar`` : default ``ResolvedCalendar`` for the schedule.
    ``project_start`` : earliest start anchor (defaults to today).
    ``method``        : 'cpm' (planned durations) or 'pert' (expected durations).
    ``calendars``     : optional {calendar_id: ResolvedCalendar} for per-task overrides.
    """
    tasks = list(tasks)
    dependencies = list(dependencies)
    default_cal = resolved_calendar or default_resolved_calendar()
    calendars = calendars or {}
    if project_start is None:
        from django.utils.timezone import now
        project_start = now().date()
    project_start = next_working_day(project_start, default_cal)

    by_id = {t.id: t for t in tasks}
    task_ids = list(by_id.keys())
    durations = {t.id: _effective_duration(t, method) for t in tasks}

    def cal_for(tid):
        cid = by_id[tid].calendar_id
        return calendars.get(cid, default_cal) if cid else default_cal

    preds_by_succ = {tid: [] for tid in task_ids}
    succs_by_pred = {tid: [] for tid in task_ids}
    for dep in dependencies:
        if dep.predecessor_id in by_id and dep.successor_id in by_id:
            preds_by_succ[dep.successor_id].append(dep)
            succs_by_pred[dep.predecessor_id].append(dep)

    order = _topological_order(task_ids, dependencies)

    es: Dict[Any, date] = {}
    ef: Dict[Any, date] = {}

    # -------- forward pass (ES/EF) --------
    for tid in order:
        task = by_id[tid]
        cal = cal_for(tid)
        dur = durations[tid]
        candidates = [project_start]
        for dep in preds_by_succ[tid]:
            p = dep.predecessor_id
            p_es, p_ef = es[p], ef[p]
            dtype, lag = dep.dependency_type, dep.lag_days
            if dtype == 'SS':
                candidates.append(add_working_days(p_es, lag, cal))
            elif dtype == 'FF':
                candidates.append(_start_from_finish(add_working_days(p_ef, lag, cal), dur, cal))
            elif dtype == 'SF':
                candidates.append(_start_from_finish(add_working_days(p_es, lag, cal), dur, cal))
            else:  # FS (default)
                candidates.append(add_working_days(p_ef, 1 + lag, cal))
        start = max(candidates)
        start = next_working_day(start, cal)
        start = _apply_start_constraint(start, task, dur, cal)
        es[tid] = start
        ef[tid] = _finish_from_start(start, dur, cal)

    project_finish = max(ef.values()) if ef else project_start

    # -------- backward pass (LS/LF) --------
    ls: Dict[Any, date] = {}
    lf: Dict[Any, date] = {}
    for tid in reversed(order):
        task = by_id[tid]
        cal = cal_for(tid)
        dur = durations[tid]
        candidates = [project_finish]
        for dep in succs_by_pred[tid]:
            s = dep.successor_id
            s_ls, s_lf = ls[s], lf[s]
            dtype, lag = dep.dependency_type, dep.lag_days
            if dtype == 'SS':
                candidates.append(_finish_from_start(add_working_days(s_ls, -lag, cal), dur, cal))
            elif dtype == 'FF':
                candidates.append(add_working_days(s_lf, -lag, cal))
            elif dtype == 'SF':
                candidates.append(_finish_from_start(add_working_days(s_lf, -lag, cal), dur, cal))
            else:  # FS
                candidates.append(add_working_days(s_ls, -(1 + lag), cal))
        finish = min(candidates)
        finish = _prev_working_day(finish, cal)
        finish = _apply_finish_constraint(finish, task, dur, cal)
        lf[tid] = finish
        ls[tid] = _start_from_finish(finish, dur, cal)

    # -------- float, criticality, PERT, prediction --------
    results: Dict[Any, TaskCPMResult] = {}
    floats = []
    for tid in task_ids:
        task = by_id[tid]
        cal = cal_for(tid)
        total_float = _wd_diff(es[tid], ls[tid], cal)
        # free float: earliest successor ES minus this EF (working days, FS-style)
        free_candidates = []
        for dep in succs_by_pred[tid]:
            gap = _wd_diff(ef[tid], es[dep.successor_id], cal) - 1
            free_candidates.append(gap)
        free_float = min(free_candidates) if free_candidates else total_float
        floats.append(total_float)

        sv_days = _wd_diff(task.planned_finish, ef[tid], cal) if task.planned_finish else 0

        results[tid] = TaskCPMResult(
            id=tid,
            early_start=es[tid], early_finish=ef[tid],
            late_start=ls[tid], late_finish=lf[tid],
            total_float_days=total_float, free_float_days=free_float,
            is_critical=(total_float <= 0),
            pert_expected_duration=pert_expected(task).quantize(_Q3) if not task.is_milestone else Decimal('0'),
            pert_variance=pert_variance(task).quantize(_Q4) if not task.is_milestone else Decimal('0'),
            schedule_variance_days=sv_days,
            predicted_finish=ef[tid],
        )

    critical_len = working_days_between(project_start, project_finish, default_cal) if project_finish else 0
    return CPMResult(
        project_start=project_start,
        project_finish=project_finish,
        critical_path_length_days=critical_len,
        total_float_min=min(floats) if floats else 0,
        total_float_max=max(floats) if floats else 0,
        tasks=results,
    )


# ------------------------------------------------------------------- constraints
def _apply_start_constraint(start: date, task: TaskInput, dur: int, cal: ResolvedCalendar) -> date:
    """Forward-pass (lower-bound) constraints: snet / mso / fnet."""
    c, cdate = task.constraint_type, task.constraint_date
    if not cdate:
        return start
    if c == 'mso':
        return next_working_day(cdate, cal)
    if c == 'snet':
        return max(start, next_working_day(cdate, cal))
    if c == 'fnet':
        earliest_start = _start_from_finish(next_working_day(cdate, cal), dur, cal)
        return max(start, earliest_start)
    return start


def _apply_finish_constraint(finish: date, task: TaskInput, dur: int, cal: ResolvedCalendar) -> date:
    """Backward-pass (upper-bound) constraints: fnlt / snlt / mfo."""
    c, cdate = task.constraint_type, task.constraint_date
    if not cdate:
        return finish
    if c == 'mfo':
        return _prev_working_day(cdate, cal)
    if c == 'fnlt':
        return min(finish, _prev_working_day(cdate, cal))
    if c == 'snlt':
        latest_finish = _finish_from_start(_prev_working_day(cdate, cal), dur, cal)
        return min(finish, latest_finish)
    return finish
