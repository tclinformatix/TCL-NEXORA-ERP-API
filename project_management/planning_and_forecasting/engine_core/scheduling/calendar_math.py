"""
Calendar-aware date math for the planning scheduler.

Pure functions over persisted calendar state. The only I/O performed is reads:
``resolve_calendar`` loads a Calendar's weekly template and holidays into plain
Python structures (a ``ResolvedCalendar``); every other function operates purely
on that structure and is fully unit-testable without a database.

Conventions (per Phase 1 SDD §8):
    add_working_days(start, n)  -> the working day reached by stepping n working
                                   days forward from the first working day on/after
                                   ``start``. So duration math is:
                                       planned_end = add_working_days(planned_start, duration - 1)
    working_days_between(a, b)  -> count of working days in the inclusive range [a, b].
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Set, Tuple


# A sensible Mon–Fri fallback used when a calendar has no weekly template rows.
_DEFAULT_WORKING_WEEKDAYS = frozenset({0, 1, 2, 3, 4})


@dataclass
class ResolvedCalendar:
    """In-memory snapshot of a Calendar's working rules."""
    working_weekdays: Set[int] = field(default_factory=set)          # 0=Mon .. 6=Sun
    holiday_dates: Set[date] = field(default_factory=set)            # explicit non-working dates
    working_override_dates: Set[date] = field(default_factory=set)   # forced working dates
    recurring_holidays: Set[Tuple[int, int]] = field(default_factory=set)  # (month, day)

    def is_working_day(self, d: date) -> bool:
        if d in self.working_override_dates:
            return True
        if d in self.holiday_dates:
            return False
        if (d.month, d.day) in self.recurring_holidays:
            return False
        return d.weekday() in self.working_weekdays


def resolve_calendar(calendar) -> ResolvedCalendar:
    """Build a ResolvedCalendar from a Calendar model instance (read-only)."""
    working_weekdays = set()
    has_workday_rows = False
    for wd in calendar.workdays.all():
        has_workday_rows = True
        if wd.is_working:
            working_weekdays.add(int(wd.weekday))

    if not has_workday_rows:
        # No weekly template configured yet — fall back to Mon–Fri.
        working_weekdays = set(_DEFAULT_WORKING_WEEKDAYS)

    holiday_dates = set()
    working_override_dates = set()
    recurring_holidays = set()
    for hol in calendar.holidays.all():
        if hol.is_working_override:
            working_override_dates.add(hol.date)
        elif hol.recurring:
            recurring_holidays.add((hol.date.month, hol.date.day))
        else:
            holiday_dates.add(hol.date)

    return ResolvedCalendar(
        working_weekdays=working_weekdays,
        holiday_dates=holiday_dates,
        working_override_dates=working_override_dates,
        recurring_holidays=recurring_holidays,
    )


def default_resolved_calendar() -> ResolvedCalendar:
    """A Mon–Fri calendar with no holidays — used when no calendar is attached."""
    return ResolvedCalendar(working_weekdays=set(_DEFAULT_WORKING_WEEKDAYS))


def next_working_day(start: date, resolved: ResolvedCalendar) -> date:
    """Smallest date >= start that is a working day."""
    guard = 0
    cur = start
    while not resolved.is_working_day(cur):
        cur += timedelta(days=1)
        guard += 1
        if guard > 3660:  # ~10 years of non-working days => misconfigured calendar
            raise ValueError("Calendar has no working days in a 10-year window.")
    return cur


def add_working_days(start: date, n: int, resolved: ResolvedCalendar) -> date:
    """
    Step ``n`` working days forward from the first working day on/after ``start``.

    n == 0 returns that first working day (so a 1-day task ends on its start day).
    Negative n steps backward.
    """
    cur = next_working_day(start, resolved)
    if n == 0:
        return cur

    step = 1 if n > 0 else -1
    remaining = abs(n)
    guard = 0
    while remaining > 0:
        cur += timedelta(days=step)
        guard += 1
        if guard > 100000:
            raise ValueError("add_working_days exceeded iteration guard; check calendar.")
        if resolved.is_working_day(cur):
            remaining -= 1
    return cur


def working_days_between(a: date, b: date, resolved: ResolvedCalendar) -> int:
    """Count of working days in the inclusive range [a, b]. 0 if b < a."""
    if b < a:
        return 0
    count = 0
    cur = a
    while cur <= b:
        if resolved.is_working_day(cur):
            count += 1
        cur += timedelta(days=1)
    return count


def working_days_in_range(start: date, end: date, resolved: ResolvedCalendar):
    """Yield each working day in the inclusive range [start, end]."""
    cur = start
    while cur <= end:
        if resolved.is_working_day(cur):
            yield cur
        cur += timedelta(days=1)


def compute_duration_days(start: date, end: date, resolved: ResolvedCalendar) -> int:
    """Working-day duration of a task spanning [start, end] inclusive."""
    return working_days_between(start, end, resolved)
