"""
Pure-engine unit tests for the auto-rescheduler (no database).
Calendar: default Mon-Fri. 2026-06-01 is a Monday.
"""
from datetime import date
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.scheduling.reschedule import (
    RescheduleTask, DependencyInput, reschedule,
)
from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    default_resolved_calendar,
)

CAL = default_resolved_calendar()
DATA = date(2026, 6, 1)   # Monday


class KeepLogicTests(SimpleTestCase):

    def test_downstream_shift(self):
        a = RescheduleTask(id='A', duration_days=5, planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 5))
        b = RescheduleTask(id='B', duration_days=3, planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 3))
        deps = [DependencyInput('A', 'B', 'FS')]
        changes = reschedule([a, b], deps, CAL, DATA, mode='keep_logic')
        self.assertEqual(changes['A'].new_start, date(2026, 6, 1))
        self.assertEqual(changes['A'].new_end, date(2026, 6, 5))
        self.assertEqual(changes['B'].new_start, date(2026, 6, 8))   # FS after Fri 5
        self.assertTrue(changes['B'].moved)

    def test_completed_predecessor_is_pinned(self):
        a = RescheduleTask(id='A', duration_days=5, actual_start=date(2026, 6, 1), actual_end=date(2026, 6, 3),
                           planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 5))
        b = RescheduleTask(id='B', duration_days=2, planned_start=date(2026, 6, 4), planned_end=date(2026, 6, 5))
        deps = [DependencyInput('A', 'B', 'FS')]
        changes = reschedule([a, b], deps, CAL, DATA, mode='keep_logic')
        self.assertEqual(changes['A'].new_end, date(2026, 6, 3))     # actual kept
        self.assertEqual(changes['B'].new_start, date(2026, 6, 4))   # day after actual finish

    def test_in_progress_keeps_actual_start(self):
        a = RescheduleTask(id='A', duration_days=10, progress=0.5, actual_start=date(2026, 6, 1),
                           planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 12))
        changes = reschedule([a], [], CAL, date(2026, 6, 8), mode='keep_logic')
        self.assertEqual(changes['A'].new_start, date(2026, 6, 1))   # actual_start preserved
        # remaining 5 wd from data date 06-08 -> 06-12
        self.assertEqual(changes['A'].new_end, date(2026, 6, 12))


class ResourceConstrainedTests(SimpleTestCase):

    def test_shared_resource_is_serialised(self):
        # A and B both need resource R, no dependency.
        a = RescheduleTask(id='A', duration_days=3, planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 3))
        b = RescheduleTask(id='B', duration_days=3, planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 3))
        res = {'A': ['R'], 'B': ['R']}
        keep = reschedule([a, b], [], CAL, DATA, mode='keep_logic')
        self.assertEqual(keep['B'].new_start, date(2026, 6, 1))       # overlap allowed without levelling

        rc = reschedule([a, b], [], CAL, DATA, mode='resource_constrained', resources_by_task=res)
        self.assertEqual(rc['A'].new_start, date(2026, 6, 1))
        self.assertEqual(rc['B'].new_start, date(2026, 6, 4))         # deferred past A's window

    def test_resource_blackout_defers_start(self):
        a = RescheduleTask(id='A', duration_days=2, planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 2))
        res = {'A': ['R']}
        busy = {'R': {date(2026, 6, 1), date(2026, 6, 2)}}   # R on leave Mon-Tue
        rc = reschedule([a], [], CAL, DATA, mode='resource_constrained',
                        resources_by_task=res, busy_by_resource=busy)
        self.assertEqual(rc['A'].new_start, date(2026, 6, 3))         # Wednesday
