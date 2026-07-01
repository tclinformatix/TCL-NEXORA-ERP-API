"""
Phase 9 · Part 3 — bridge ``ReportSchedule`` ⇄ ``django_celery_beat``.

A ``ReportSchedule`` row owns a backing ``PeriodicTask`` (+ ``CrontabSchedule``)
that the beat ``DatabaseScheduler`` fires on its cron. This module is the single
place that parses the 5-field cron expression and keeps the beat objects in sync
on create/update/delete — the feature never edits ``PeriodicTask`` rows directly
elsewhere.
"""

import json

from django.core.exceptions import ValidationError

BEAT_TASK_PATH = 'project_management.planning_and_forecasting.tasks.run_scheduled_report'


def parse_cron(expression):
    """
    Split a 5-field crontab string into the field map django_celery_beat expects.

    ``"m h dom mon dow"`` → ``{minute, hour, day_of_month, month_of_year, day_of_week}``.
    Raises ``ValidationError`` for anything but 5 whitespace-separated fields.
    """
    parts = (expression or '').split()
    if len(parts) != 5:
        raise ValidationError(
            "cron_expression must have 5 fields: 'minute hour day-of-month month day-of-week'.")
    minute, hour, dom, mon, dow = parts
    return {'minute': minute, 'hour': hour, 'day_of_month': dom,
            'month_of_year': mon, 'day_of_week': dow}


def _task_name(schedule):
    return f"pf-report-schedule-{schedule.id}"


def sync_periodic_task(schedule):
    """
    Create/update the backing ``CrontabSchedule`` + ``PeriodicTask`` for a schedule
    and link it (``schedule.periodic_task``). ``enabled`` tracks ``is_active``.
    Returns the ``PeriodicTask``. Caller saves ``schedule`` (we set the FK only).
    """
    from django_celery_beat.models import CrontabSchedule, PeriodicTask

    fields = parse_cron(schedule.cron_expression)
    crontab, _ = CrontabSchedule.objects.get_or_create(**fields)

    args = json.dumps([str(schedule.id)])
    task, created = PeriodicTask.objects.update_or_create(
        name=_task_name(schedule),
        defaults={
            'task': BEAT_TASK_PATH,
            'crontab': crontab,
            'interval': None,
            'args': args,
            'enabled': schedule.is_active,
            'description': f"Report schedule '{schedule.name}'",
        },
    )
    schedule.periodic_task = task
    return task


def delete_periodic_task(schedule):
    """Remove the backing beat task for a schedule (idempotent)."""
    from django_celery_beat.models import PeriodicTask
    PeriodicTask.objects.filter(name=_task_name(schedule)).delete()


def next_run_estimate(schedule):
    """Best-effort next-fire datetime from the crontab (None if not resolvable)."""
    from django.utils.timezone import now
    try:
        task = schedule.periodic_task
        if not task or not task.crontab:
            return None
        return now() + task.crontab.schedule.remaining_estimate(now())
    except Exception:  # pragma: no cover - estimate is advisory only
        return None
