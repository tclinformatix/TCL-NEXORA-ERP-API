"""
Baseline capture & plan-vs-baseline variance — pure computation helpers.

`build_baseline_snapshots` returns the field values to persist; `compute_task_variance`
returns a variance dict. Persistence is the caller's responsibility.
"""

from decimal import Decimal


def baseline_fields_for_task(task):
    """The inline baseline_* values to copy from a task's current plan."""
    return {
        'baseline_start': task.planned_start,
        'baseline_end': task.planned_end,
        'baseline_duration_days': task.planned_duration_days or (
            (task.planned_end - task.planned_start).days + 1 if (task.planned_start and task.planned_end) else None
        ),
    }


def snapshot_values_for_task(task):
    """The values for a TaskBaselineSnapshot row capturing a task at freeze time."""
    fields = baseline_fields_for_task(task)
    return {
        'baseline_start': fields['baseline_start'],
        'baseline_end': fields['baseline_end'],
        'baseline_duration_days': fields['baseline_duration_days'],
        'baseline_progress': task.progress_percentage or Decimal('0'),
        'baseline_cost': task.budget_at_completion,
    }


def _days(a, b):
    if a is None or b is None:
        return 0
    return (a - b).days


def compute_task_variance(task):
    """
    Variance = current plan/actual − baseline (positive finish variance = late).
    Uses actual_* when present, otherwise planned_*. Returns a dict or None when
    the task has no baseline captured.
    """
    if not task.baseline_start and not task.baseline_end:
        return None

    current_start = task.actual_start or task.planned_start
    current_finish = task.actual_end or task.planned_end
    current_duration = task.planned_duration_days or (
        (current_finish - current_start).days + 1 if (current_start and current_finish) else 0
    )
    baseline_duration = task.baseline_duration_days or (
        (task.baseline_end - task.baseline_start).days + 1
        if (task.baseline_start and task.baseline_end) else 0
    )

    return {
        'start_variance_days': _days(current_start, task.baseline_start),
        'finish_variance_days': _days(current_finish, task.baseline_end),
        'duration_variance_days': (current_duration or 0) - (baseline_duration or 0),
        'progress_variance': Decimal(str(task.progress_percentage or 0)),
        'cost_variance': Decimal('0'),
    }
