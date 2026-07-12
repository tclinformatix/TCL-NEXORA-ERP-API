"""
Register the HRM-sync Celery tasks with ``django_celery_beat`` so the scheduled
pull channel runs out-of-the-box.

The real-time webhook push is the low-latency channel; this scheduled pull is the
coverage/guarantee channel that reconciles any drift. ``register_sync_schedules``
is idempotent (``update_or_create``), so it is safe to run on every deploy — call
it from the ``register_sync_schedules`` management command.

Cadences default to the values below and can be overridden per environment via
``settings.SYNC_BEAT_SCHEDULES`` (a list of ``(name, task_path, cron)`` tuples).
"""

import logging

from django.conf import settings
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

# (periodic-task name, dotted task path, 5-field cron expression)
DEFAULT_SCHEDULES = [
    # Full reconciliation of every entity — nightly.
    ('sync-all-reconciliation', 'sync_consumer.tasks.sync_all_task', '0 2 * * *'),
    # Volatile planning data — a few times a day so pull stays fresh even if a
    # webhook was missed.
    ('sync-leave', 'sync_consumer.tasks.sync_leave_task', '0 */6 * * *'),
    ('sync-attendance', 'sync_consumer.tasks.sync_attendance_task', '30 */6 * * *'),
    # Liveness monitoring of the HRM provider.
    ('sync-hrm-health', 'sync_consumer.tasks.check_hrm_health_task', '*/15 * * * *'),
]


def parse_cron(expression):
    """Split a 5-field crontab string into the field map beat expects."""
    parts = (expression or '').split()
    if len(parts) != 5:
        raise ValidationError(
            "cron must have 5 fields: 'minute hour day-of-month month day-of-week'.")
    minute, hour, dom, mon, dow = parts
    return {'minute': minute, 'hour': hour, 'day_of_month': dom,
            'month_of_year': mon, 'day_of_week': dow}


def register_sync_schedules():
    """
    Create/update the backing ``CrontabSchedule`` + ``PeriodicTask`` rows for every
    configured sync schedule. Returns the list of task names registered.
    """
    from django_celery_beat.models import CrontabSchedule, PeriodicTask

    schedules = getattr(settings, 'SYNC_BEAT_SCHEDULES', DEFAULT_SCHEDULES)
    registered = []

    for name, task_path, cron in schedules:
        crontab, _ = CrontabSchedule.objects.get_or_create(**parse_cron(cron))
        PeriodicTask.objects.update_or_create(
            name=name,
            defaults={
                'task': task_path,
                'crontab': crontab,
                'interval': None,
                'enabled': True,
                'description': f"HRM sync — {name}",
            },
        )
        registered.append(name)
        logger.info("Registered sync schedule '%s' (%s) -> %s", name, cron, task_path)

    return registered
