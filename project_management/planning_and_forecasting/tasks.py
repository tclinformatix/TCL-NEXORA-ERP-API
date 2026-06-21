"""
Celery tasks for the Planning & Forecasting module (Phase 4).

Heavy/async schedule computation runs here, never inline in a request:
- ``run_simulation_task`` — Monte-Carlo schedule simulation (writes a ``SimulationRun``).
- ``nightly_forecast_refresh_task`` — periodic CPM recalc + EVM snapshot for active schedules
  (wire to django_celery_beat when desired).
"""

import logging
from datetime import date

from celery import shared_task
from django.utils.timezone import now

logger = logging.getLogger(__name__)


def _build_sim_inputs(schedule):
    """Assemble (sim_tasks, dependencies, resolved_calendar, project_start) from a schedule."""
    from .models import TaskDependency, TaskEstimate
    from .engine_core.scheduling.calendar_math import (
        resolve_calendar, default_resolved_calendar, working_days_between,
    )
    from .engine_core.simulation.montecarlo import SimTask

    resolved = resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()
    all_tasks = list(schedule.tasks.all())
    parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
    leaf = [t for t in all_tasks if t.id not in parent_ids]
    leaf_ids = {t.id for t in leaf}
    estimates = {e.task_id: e for e in TaskEstimate.objects.filter(task_id__in=leaf_ids)}

    def duration(t):
        if t.is_milestone or t.task_type == 'milestone':
            return 0
        if t.planned_duration_days:
            return int(t.planned_duration_days)
        if t.planned_start and t.planned_end:
            return max(1, working_days_between(t.planned_start, t.planned_end, resolved))
        return 1

    sim_tasks = []
    for t in leaf:
        est = estimates.get(t.id)
        sim_tasks.append(SimTask(
            id=t.id, planned_duration_days=duration(t),
            is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
            constraint_type=t.constraint_type or 'asap', constraint_date=t.constraint_date,
            optimistic_days=float(est.optimistic_days) if est and est.optimistic_days is not None else None,
            most_likely_days=float(est.most_likely_days) if est and est.most_likely_days is not None else None,
            pessimistic_days=float(est.pessimistic_days) if est and est.pessimistic_days is not None else None,
        ))
    deps = [(p, s, dt, lag) for (p, s, dt, lag) in
            TaskDependency.objects.filter(predecessor__schedule=schedule, successor__schedule=schedule)
            .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days')
            if p in leaf_ids and s in leaf_ids]
    project_start = schedule.planning_start_date or now().date()
    return sim_tasks, deps, resolved, project_start


@shared_task(bind=True, max_retries=1)
def run_simulation_task(self, simulation_run_id):
    """Execute a queued Monte-Carlo SimulationRun and persist the distribution."""
    from .models import SimulationRun
    from .engine_core.simulation.montecarlo import run_simulation

    run = SimulationRun.objects.filter(pk=simulation_run_id).first()
    if not run:
        logger.warning(f"SimulationRun {simulation_run_id} not found.")
        return None

    run.status = 'running'
    run.save(update_fields=['status'])
    try:
        sim_tasks, deps, resolved, project_start = _build_sim_inputs(run.schedule)
        if not sim_tasks:
            raise ValueError("Schedule has no schedulable tasks to simulate.")
        result = run_simulation(sim_tasks, deps, resolved, project_start,
                                iterations=run.iterations, method=run.method)
        run.p10_finish = result.p10_finish
        run.p50_finish = result.p50_finish
        run.p80_finish = result.p80_finish
        run.p90_finish = result.p90_finish
        run.mean_finish = result.mean_finish
        run.std_dev_days = result.std_dev_days
        run.critical_index = result.critical_index
        run.status = 'done'
        run.completed_at = now()
        run.error_message = None
        run.save()
        return str(run.id)
    except Exception as e:
        logger.error(f"SimulationRun {simulation_run_id} failed: {e}", exc_info=True)
        run.status = 'failed'
        run.error_message = str(e)[:2000]
        run.completed_at = now()
        run.save(update_fields=['status', 'error_message', 'completed_at'])
        return None


def recompute_cpm_writeback(schedule):
    """Run CPM for a schedule and write ES/EF/LS/LF + float + is_critical_path back onto its
    leaf tasks. Engine-only (no request/audit) — used by the beat task. Idempotent."""
    from .models import ScheduleTask, TaskDependency
    from .engine_core.scheduling.calendar_math import (
        resolve_calendar, default_resolved_calendar, working_days_between,
    )
    from .engine_core.scheduling.cpm import TaskInput, DependencyInput, compute_cpm

    resolved = resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()
    all_tasks = list(schedule.tasks.all())
    parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
    leaf = {t.id: t for t in all_tasks if t.id not in parent_ids}
    if not leaf:
        return 0

    def duration(t):
        if t.is_milestone or t.task_type == 'milestone':
            return 0
        if t.planned_duration_days:
            return int(t.planned_duration_days)
        if t.planned_start and t.planned_end:
            return max(1, working_days_between(t.planned_start, t.planned_end, resolved))
        return 1

    tinputs = [TaskInput(
        id=t.id, duration_days=duration(t),
        is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
        constraint_type=t.constraint_type or 'asap', constraint_date=t.constraint_date,
        planned_finish=t.planned_end,
    ) for t in leaf.values()]
    deps = [DependencyInput(p, s, dt, lag) for (p, s, dt, lag) in
            TaskDependency.objects.filter(predecessor__schedule=schedule, successor__schedule=schedule)
            .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days')
            if p in leaf and s in leaf]
    result = compute_cpm(tinputs, deps, resolved, project_start=schedule.planning_start_date)

    updates = []
    for tid, r in result.tasks.items():
        t = leaf[tid]
        t.early_start, t.early_finish = r.early_start, r.early_finish
        t.late_start, t.late_finish = r.late_start, r.late_finish
        t.total_float_days, t.free_float_days = r.total_float_days, r.free_float_days
        t.is_critical_path = r.is_critical
        updates.append(t)
    ScheduleTask.objects.bulk_update(
        updates, ['early_start', 'early_finish', 'late_start', 'late_finish',
                  'total_float_days', 'free_float_days', 'is_critical_path'])
    return len(updates)


@shared_task(bind=True)
def nightly_forecast_refresh_task(self):
    """Recompute CPM write-back for every active schedule (wire to django_celery_beat)."""
    from .models import ProjectSchedule
    refreshed = 0
    for schedule in ProjectSchedule.objects.filter(status='active').iterator():
        try:
            recompute_cpm_writeback(schedule)
            refreshed += 1
        except Exception as e:  # pragma: no cover - defensive
            logger.error(f"Nightly refresh skipped {schedule.id}: {e}", exc_info=True)
    return {'schedules_refreshed': refreshed}
