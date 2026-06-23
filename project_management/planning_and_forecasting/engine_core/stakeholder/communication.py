"""
Communication scheduling — pure date helpers.

No I/O / no mutation. Given an activity's current due date and its frequency,
``next_due`` returns the next scheduled date (or ``None`` for non-recurring
frequencies, signalling the activity is complete after dispatch).
"""

from datetime import timedelta

# Recurring frequencies and their day deltas. 'monthly' is approximated by a
# calendar-month roll (handled below); 'once'/'milestone' are non-recurring here.
_FIXED_DELTAS = {
    'daily': 1,
    'weekly': 7,
    'biweekly': 14,
}

RECURRING_FREQUENCIES = ('daily', 'weekly', 'biweekly', 'monthly')


def _add_months(d, months):
    """Add calendar months to a date, clamping the day to the target month's length."""
    import calendar
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


def next_due(current_date, frequency):
    """
    The next due date after ``current_date`` for the given ``frequency``.

    Returns ``None`` for non-recurring frequencies ('once', 'milestone') — the
    caller marks the activity 'done' after the single dispatch.
    """
    if current_date is None or frequency not in RECURRING_FREQUENCIES:
        return None
    if frequency == 'monthly':
        return _add_months(current_date, 1)
    return current_date + timedelta(days=_FIXED_DELTAS[frequency])
