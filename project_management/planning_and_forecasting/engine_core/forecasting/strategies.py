"""
Completion-prediction strategies — pure, behind a Strategy interface.

Each strategy turns a ``PredictionContext`` (planned span, current progress, SPI,
earned-schedule SV-days, and the progress time-series) into a ``PredictionResult``
(predicted finish date + confidence). ``get_strategy(name)`` is the registry — the
**Phase 10 ML hook**: an ML predictor implements the same interface and registers here.

No I/O; fully unit-testable. ``Composite`` (default) blends the strategies that
produced a result.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_CEILING
from typing import List, Optional, Tuple

from ..scheduling.calendar_math import (
    ResolvedCalendar, default_resolved_calendar,
    add_working_days, working_days_between,
)


@dataclass
class PredictionContext:
    planned_start: date
    planned_end: date
    as_of: date
    overall_progress: float = 0.0            # 0..1
    spi: Optional[float] = None
    schedule_variance_days: Optional[int] = None     # earned-schedule, +ve = ahead
    progress_points: List[Tuple[date, float]] = field(default_factory=list)  # (date, cumulative 0..1)
    resolved: ResolvedCalendar = None

    def cal(self) -> ResolvedCalendar:
        return self.resolved or default_resolved_calendar()


@dataclass
class PredictionResult:
    predicted_finish: Optional[date]
    confidence: float
    method: str
    detail: dict = field(default_factory=dict)


def _ceil(x: float) -> int:
    return int(Decimal(str(x)).to_integral_value(rounding=ROUND_CEILING))


class CompletionStrategy:
    name = 'base'

    def predict(self, ctx: PredictionContext) -> Optional[PredictionResult]:
        raise NotImplementedError


class SpiExtrapolation(CompletionStrategy):
    """Finish = planned duration / SPI, from the planned start."""
    name = 'spi_extrapolation'

    def predict(self, ctx):
        if not ctx.spi or ctx.spi <= 0:
            return None
        cal = ctx.cal()
        planned_wd = working_days_between(ctx.planned_start, ctx.planned_end, cal)
        if planned_wd <= 0:
            return None
        forecast_wd = _ceil(planned_wd / ctx.spi)
        predicted = add_working_days(ctx.planned_start, max(0, forecast_wd - 1), cal)
        return PredictionResult(predicted, 0.60, self.name, {'spi': ctx.spi, 'forecast_wd': forecast_wd})


class EarnedSchedule(CompletionStrategy):
    """Shift the planned finish by the earned-schedule slippage."""
    name = 'earned_schedule'

    def predict(self, ctx):
        if ctx.schedule_variance_days is None:
            return None
        cal = ctx.cal()
        # +ve sv = ahead -> earlier finish; -ve = behind -> later finish
        predicted = add_working_days(ctx.planned_end, -ctx.schedule_variance_days, cal)
        return PredictionResult(predicted, 0.60, self.name, {'sv_days': ctx.schedule_variance_days})


class VelocityTrend(CompletionStrategy):
    """Moving-average progress velocity extrapolated to 100%."""
    name = 'velocity_trend'

    def predict(self, ctx):
        pts = sorted(ctx.progress_points, key=lambda p: p[0])
        if len(pts) < 2 or ctx.overall_progress >= 1.0:
            return None
        cal = ctx.cal()
        first_d, first_p = pts[0]
        last_d, last_p = pts[-1]
        span_wd = working_days_between(first_d, last_d, cal) - 1
        if span_wd <= 0:
            return None
        velocity = (last_p - first_p) / span_wd       # progress fraction per working day
        if velocity <= 0:
            return None
        remaining = 1.0 - ctx.overall_progress
        remaining_wd = _ceil(remaining / velocity)
        predicted = add_working_days(ctx.as_of, remaining_wd, cal)
        return PredictionResult(predicted, 0.50, self.name,
                                {'velocity_per_wd': round(velocity, 5), 'remaining_wd': remaining_wd})


class LinearRegression(CompletionStrategy):
    """Least-squares fit of progress vs working-day index, extrapolated to 1.0."""
    name = 'linear_regression'

    def predict(self, ctx):
        pts = sorted(ctx.progress_points, key=lambda p: p[0])
        if len(pts) < 2 or ctx.overall_progress >= 1.0:
            return None
        cal = ctx.cal()
        xs = [working_days_between(ctx.planned_start, d, cal) - 1 for d, _ in pts]
        ys = [p for _, p in pts]
        n = len(xs)
        mean_x = sum(xs) / n
        mean_y = sum(ys) / n
        denom = sum((x - mean_x) ** 2 for x in xs)
        if denom == 0:
            return None
        slope = sum((xs[i] - mean_x) * (ys[i] - mean_y) for i in range(n)) / denom
        if slope <= 0:
            return None
        intercept = mean_y - slope * mean_x
        x_at_full = (1.0 - intercept) / slope
        idx = max(0, _ceil(x_at_full))
        predicted = add_working_days(ctx.planned_start, idx, cal)
        return PredictionResult(predicted, 0.55, self.name, {'slope': round(slope, 6)})


class Composite(CompletionStrategy):
    """Blend of every strategy that produced a result (mean date + mean confidence)."""
    name = 'composite'

    def __init__(self, members=None):
        self.members = members or [SpiExtrapolation(), EarnedSchedule(), VelocityTrend(), LinearRegression()]

    def predict(self, ctx):
        results = [r for r in (m.predict(ctx) for m in self.members) if r and r.predicted_finish]
        if not results:
            return None
        ordinals = [r.predicted_finish.toordinal() for r in results]
        predicted = date.fromordinal(round(sum(ordinals) / len(ordinals)))
        confidence = round(sum(r.confidence for r in results) / len(results), 3)
        return PredictionResult(predicted, confidence, self.name,
                                {'members': {r.method: r.predicted_finish.isoformat() for r in results}})


_REGISTRY = {
    'spi_extrapolation': SpiExtrapolation,
    'earned_schedule': EarnedSchedule,
    'velocity_trend': VelocityTrend,
    'linear_regression': LinearRegression,
    'composite': Composite,
}


def get_strategy(name: str = 'composite') -> CompletionStrategy:
    """Registry lookup — the Phase 10 ML hook. Defaults to Composite."""
    return _REGISTRY.get((name or 'composite').lower(), Composite)()
