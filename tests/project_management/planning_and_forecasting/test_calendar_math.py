"""
Unit tests for the calendar-aware scheduling math (pure functions, no DB).
"""
from datetime import date
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    ResolvedCalendar, add_working_days, working_days_between, next_working_day,
    working_days_in_range, default_resolved_calendar,
)


class CalendarMathTestCase(SimpleTestCase):

    def setUp(self):
        # Mon–Fri working week, no holidays.
        self.mon_fri = ResolvedCalendar(working_weekdays={0, 1, 2, 3, 4})
        # Six-day week (Mon–Sat).
        self.six_day = ResolvedCalendar(working_weekdays={0, 1, 2, 3, 4, 5})

    def test_default_calendar_is_mon_fri(self):
        cal = default_resolved_calendar()
        self.assertEqual(cal.working_weekdays, {0, 1, 2, 3, 4})

    def test_is_working_day_weekend(self):
        # 2026-06-13 is a Saturday, 2026-06-14 Sunday.
        self.assertFalse(self.mon_fri.is_working_day(date(2026, 6, 13)))
        self.assertFalse(self.mon_fri.is_working_day(date(2026, 6, 14)))
        self.assertTrue(self.mon_fri.is_working_day(date(2026, 6, 15)))  # Monday

    def test_next_working_day_skips_weekend(self):
        # Saturday -> Monday
        self.assertEqual(next_working_day(date(2026, 6, 13), self.mon_fri), date(2026, 6, 15))

    def test_add_working_days_zero_returns_first_working_day(self):
        # Friday 2026-06-12, duration 1 day -> ends same Friday.
        self.assertEqual(add_working_days(date(2026, 6, 12), 0, self.mon_fri), date(2026, 6, 12))

    def test_add_working_days_spans_weekend(self):
        # Friday + 1 working day -> Monday (skips Sat/Sun).
        self.assertEqual(add_working_days(date(2026, 6, 12), 1, self.mon_fri), date(2026, 6, 15))

    def test_add_working_days_five_day_task(self):
        # Mon 2026-06-15, 5-day task -> end = start + 4 wd = Fri 2026-06-19.
        self.assertEqual(add_working_days(date(2026, 6, 15), 4, self.mon_fri), date(2026, 6, 19))

    def test_add_working_days_with_holiday(self):
        cal = ResolvedCalendar(
            working_weekdays={0, 1, 2, 3, 4},
            holiday_dates={date(2026, 6, 17)},  # Wednesday holiday
        )
        # Mon + 4 wd would normally be Fri; with Wed off it shifts to next Mon.
        self.assertEqual(add_working_days(date(2026, 6, 15), 4, cal), date(2026, 6, 22))

    def test_working_override_makes_holiday_work(self):
        cal = ResolvedCalendar(
            working_weekdays={0, 1, 2, 3, 4},
            working_override_dates={date(2026, 6, 13)},  # Saturday forced working
        )
        self.assertTrue(cal.is_working_day(date(2026, 6, 13)))

    def test_recurring_holiday(self):
        cal = ResolvedCalendar(
            working_weekdays={0, 1, 2, 3, 4},
            recurring_holidays={(12, 25)},  # Christmas every year
        )
        self.assertFalse(cal.is_working_day(date(2026, 12, 25)))
        self.assertFalse(cal.is_working_day(date(2027, 12, 25)))

    def test_working_days_between_inclusive(self):
        # Mon 15 .. Fri 19 = 5 working days.
        self.assertEqual(working_days_between(date(2026, 6, 15), date(2026, 6, 19), self.mon_fri), 5)
        # Includes the weekend in the span but not counted: Mon 15 .. Mon 22 = 6.
        self.assertEqual(working_days_between(date(2026, 6, 15), date(2026, 6, 22), self.mon_fri), 6)

    def test_working_days_between_reversed_is_zero(self):
        self.assertEqual(working_days_between(date(2026, 6, 19), date(2026, 6, 15), self.mon_fri), 0)

    def test_six_day_week_counts_saturday(self):
        self.assertEqual(working_days_between(date(2026, 6, 15), date(2026, 6, 20), self.six_day), 6)

    def test_working_days_in_range_generator(self):
        days = list(working_days_in_range(date(2026, 6, 12), date(2026, 6, 15), self.mon_fri))
        self.assertEqual(days, [date(2026, 6, 12), date(2026, 6, 15)])
