"""
Pure-engine unit tests for completion-prediction strategies + burn series.
Calendar: default Mon-Fri. 2026-06-01 is a Monday.
"""
from datetime import date
from decimal import Decimal
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.forecasting.strategies import (
    PredictionContext, get_strategy,
    SpiExtrapolation, EarnedSchedule, VelocityTrend, LinearRegression, Composite,
)
from project_management.planning_and_forecasting.engine_core.forecasting.burn import build_series
from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    default_resolved_calendar,
)

CAL = default_resolved_calendar()


def _ctx(**kw):
    base = dict(planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 5),
                as_of=date(2026, 6, 5), overall_progress=0.5, resolved=CAL)
    base.update(kw)
    return PredictionContext(**base)


class StrategyTests(SimpleTestCase):

    def test_spi_extrapolation(self):
        r = SpiExtrapolation().predict(_ctx(spi=0.5))
        # 5 planned wd / 0.5 = 10 wd from start -> 06-12
        self.assertEqual(r.predicted_finish, date(2026, 6, 12))

    def test_spi_none_when_no_spi(self):
        self.assertIsNone(SpiExtrapolation().predict(_ctx(spi=None)))

    def test_earned_schedule_behind(self):
        r = EarnedSchedule().predict(_ctx(schedule_variance_days=-3))
        # planned_end 06-05 shifted 3 wd later -> 06-10
        self.assertEqual(r.predicted_finish, date(2026, 6, 10))

    def test_velocity_trend(self):
        pts = [(date(2026, 6, 1), 0.0), (date(2026, 6, 5), 0.5)]
        r = VelocityTrend().predict(_ctx(progress_points=pts, overall_progress=0.5))
        self.assertIsNotNone(r)
        self.assertGreater(r.predicted_finish, date(2026, 6, 5))

    def test_linear_regression(self):
        pts = [(date(2026, 6, 1), 0.0), (date(2026, 6, 5), 0.5)]
        r = LinearRegression().predict(_ctx(progress_points=pts, overall_progress=0.5))
        self.assertEqual(r.predicted_finish, date(2026, 6, 11))   # x_at_full = 8 wd from start

    def test_composite_blends(self):
        pts = [(date(2026, 6, 1), 0.0), (date(2026, 6, 5), 0.5)]
        r = Composite().predict(_ctx(spi=0.5, schedule_variance_days=-3, progress_points=pts))
        self.assertIsNotNone(r)
        self.assertIn('members', r.detail)
        self.assertGreaterEqual(len(r.detail['members']), 2)

    def test_registry(self):
        self.assertIsInstance(get_strategy('spi_extrapolation'), SpiExtrapolation)
        self.assertIsInstance(get_strategy(), Composite)
        self.assertIsInstance(get_strategy('unknown'), Composite)


class BurnSeriesTests(SimpleTestCase):

    def test_build_series_remaining_and_velocity(self):
        totals = [
            {'date': date(2026, 6, 1), 'planned': 0, 'actual': 0},
            {'date': date(2026, 6, 8), 'planned': 50, 'actual': 40},
        ]
        pts = build_series(totals, 'burn_down', 100, CAL)
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[1].remaining, Decimal('60.0000'))   # 100 - 40
        # velocity = 40 earned over wd(06-01..06-08)-1 = 5 working days -> 8
        self.assertEqual(pts[1].velocity, Decimal('8.0000'))
