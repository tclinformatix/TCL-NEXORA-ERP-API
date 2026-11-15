"""Available hours of a work center: its hours per day on each of its working weekdays."""
from datetime import timedelta
from decimal import Decimal

from production.production_setup.models import WEEKDAY_LABELS, default_working_days


def working_day_set(work_center):
    return set(work_center.working_days or default_working_days())


def working_days_in(work_center, date_from, date_to):
    """How many of the work center's working weekdays fall in ``date_from``…``date_to`` (inclusive)."""
    if date_to < date_from:
        return 0
    days = working_day_set(work_center)
    total = (date_to - date_from).days + 1
    weeks, rest = divmod(total, 7)
    count = weeks * len(days)
    start = date_from + timedelta(days=weeks * 7)
    count += sum(1 for i in range(rest) if (start + timedelta(days=i)).weekday() in days)
    return count


def available_hours(work_center, date_from, date_to):
    return Decimal(work_center.hours_per_day) * working_days_in(work_center, date_from, date_to)


def working_days_label(days):
    """'Sat–Thu' for a run that wraps the week, 'Mon, Wed' for a scattered set, 'Every day' for all seven."""
    days = sorted(set(days or default_working_days()))
    if len(days) == 7:
        return 'Every day'
    # Rotate so the run starts after the first gap, then see if it is one contiguous block.
    for start in days:
        if (start - 1) % 7 not in days:
            run = [(start + i) % 7 for i in range(len(days))]
            if set(run) == set(days):
                if len(run) == 1:
                    return WEEKDAY_LABELS[run[0]]
                return f'{WEEKDAY_LABELS[run[0]]}–{WEEKDAY_LABELS[run[-1]]}'
            break
    order = sorted(days, key=lambda d: (d - 5) % 7)  # list Saturday-first, the local week
    return ', '.join(WEEKDAY_LABELS[d] for d in order)
