"""
Resource availability computation (Phase 2 · Part 2).

Pure functions over persisted/derived state. ``compute_availability`` produces
one ``AvailabilityDay`` per calendar day in a range:

    base hours (calendar working day) - leave / holiday / maintenance / shift-off

The base comes from the resource's calendar (per-weekday working hours, falling
back to the resource's ``capacity_per_day`` when the weekly template has no
hours configured). Exceptions are supplied by the caller as a date-keyed dict so
the engine performs no I/O and stays unit-testable. When no exceptions and no
calendar are supplied the result is the calendar-only baseline (the SDD
"calendar fallback" used before any HRM/asset sync has run).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Optional

from ..scheduling.calendar_math import ResolvedCalendar, default_resolved_calendar


@dataclass
class AvailabilityException:
    """A non-calendar override for a single day (leave/maintenance/manual/...)."""
    reason: str
    source: str
    available_hours: Decimal = Decimal('0')
    reference_id: Optional[str] = None


@dataclass
class AvailabilityDay:
    day: date
    available_hours: Decimal
    reason: str
    source: str
    reference_id: Optional[str] = None


def compute_availability(
    start: date,
    end: date,
    capacity_per_day: Decimal,
    resolved: Optional[ResolvedCalendar] = None,
    weekday_hours: Optional[Dict[int, Decimal]] = None,
    exceptions: Optional[Dict[date, AvailabilityException]] = None,
):
    """
    Return a list of ``AvailabilityDay`` for the inclusive range [start, end].

    Priority per day: an explicit ``exceptions[day]`` wins; otherwise a calendar
    working day yields its base hours (``weekday_hours`` or ``capacity_per_day``)
    and a non-working day yields zero (holiday vs shift_off).
    """
    resolved = resolved or default_resolved_calendar()
    weekday_hours = weekday_hours or {}
    exceptions = exceptions or {}
    capacity_per_day = Decimal(capacity_per_day or 0)

    days = []
    cur = start
    while cur <= end:
        exc = exceptions.get(cur)
        if exc is not None:
            days.append(AvailabilityDay(cur, Decimal(exc.available_hours or 0),
                                        exc.reason, exc.source, exc.reference_id))
        elif resolved.is_working_day(cur):
            hours = weekday_hours.get(cur.weekday())
            if not hours or Decimal(hours) <= 0:
                hours = capacity_per_day
            days.append(AvailabilityDay(cur, Decimal(hours), 'working', 'calendar'))
        else:
            is_holiday = (cur in resolved.holiday_dates
                          or (cur.month, cur.day) in resolved.recurring_holidays)
            days.append(AvailabilityDay(cur, Decimal('0'),
                                        'holiday' if is_holiday else 'shift_off', 'calendar'))
        cur += timedelta(days=1)
    return days


def total_available_hours(days) -> Decimal:
    """Sum of available hours across a list of AvailabilityDay (forecast helper)."""
    return sum((d.available_hours for d in days), Decimal('0'))
