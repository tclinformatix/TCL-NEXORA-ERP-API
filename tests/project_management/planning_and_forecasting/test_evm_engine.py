"""
Pure-engine unit tests for EVM metrics + earned-schedule (no database).
Calendar: default Mon-Fri. 2026-06-01 is a Monday.
"""
from datetime import date
from decimal import Decimal
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.evm.metrics import (
    evm_indices, planned_value, earned_schedule_days,
)
from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    default_resolved_calendar,
)

CAL = default_resolved_calendar()


class EVMIndexTests(SimpleTestCase):

    def test_indices(self):
        m = evm_indices(bac=1000, pv=800, ev=600, ac=500)
        self.assertEqual(m['spi'], Decimal('0.7500'))
        self.assertEqual(m['cpi'], Decimal('1.2000'))
        self.assertEqual(m['sv'], Decimal('-200.0000'))
        self.assertEqual(m['cv'], Decimal('100.0000'))
        self.assertEqual(m['eac'], Decimal('833.3333'))
        self.assertEqual(m['vac'], Decimal('166.6667'))
        self.assertEqual(m['tcpi'], Decimal('0.8000'))   # (1000-600)/(1000-500)

    def test_zero_guards(self):
        m = evm_indices(bac=0, pv=0, ev=0, ac=0)
        self.assertIsNone(m['spi'])
        self.assertIsNone(m['cpi'])
        self.assertIsNone(m['tcpi'])


class PlannedValueTests(SimpleTestCase):

    def test_partial_accrual(self):
        items = [{'amount': 1000, 'start': date(2026, 6, 1), 'end': date(2026, 6, 5)}]
        # by Wed 06-03: 3 of 5 working days -> 60%
        self.assertEqual(planned_value(items, date(2026, 6, 3), CAL), Decimal('600'))

    def test_before_and_after(self):
        items = [{'amount': 1000, 'start': date(2026, 6, 8), 'end': date(2026, 6, 12)}]
        self.assertEqual(planned_value(items, date(2026, 6, 1), CAL), Decimal('0'))
        self.assertEqual(planned_value(items, date(2026, 6, 30), CAL), Decimal('1000'))


class EarnedScheduleTests(SimpleTestCase):

    def test_behind_schedule_is_negative(self):
        items = [{'amount': 1000, 'start': date(2026, 6, 1), 'end': date(2026, 6, 5)}]
        # EV fully earned (1000) by 06-05; if we're at 06-10 we are behind.
        sv = earned_schedule_days(items, 1000, date(2026, 6, 10),
                                  date(2026, 6, 1), date(2026, 6, 30), CAL)
        self.assertLess(sv, 0)

    def test_on_track_is_zero(self):
        items = [{'amount': 1000, 'start': date(2026, 6, 1), 'end': date(2026, 6, 5)}]
        # EV=600 -> PV reaches 600 at 06-03; as_of 06-03 -> 0
        sv = earned_schedule_days(items, 600, date(2026, 6, 3),
                                  date(2026, 6, 1), date(2026, 6, 30), CAL)
        self.assertEqual(sv, 0)
