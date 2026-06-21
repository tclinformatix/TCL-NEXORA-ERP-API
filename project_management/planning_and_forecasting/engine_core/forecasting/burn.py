"""
Burn-down / burn-up / S-curve series — pure shaping.

The service supplies per-bucket planned & actual totals (in any consistent unit —
budget base currency or duration-weighted progress points); this module derives
``remaining`` (per series type) and per-point ``velocity`` (units earned per
working day since the previous point). No I/O.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import List

from ..scheduling.calendar_math import ResolvedCalendar, default_resolved_calendar, working_days_between

_Q4 = Decimal('0.0001')


@dataclass
class BurnPoint:
    as_of_date: date
    planned_value: Decimal
    actual_value: Decimal
    scope_total: Decimal
    remaining: Decimal
    velocity: Decimal


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def build_series(bucket_totals: List[dict], series_type: str, scope_total,
                 resolved: ResolvedCalendar = None) -> List[BurnPoint]:
    """
    ``bucket_totals``: sorted [{date, planned, actual}].
    ``series_type``: burn_down | burn_up | s_curve.

    burn_down → remaining = scope − actual; burn_up/s_curve → remaining = scope − actual
    too (kept for charting), with actual/planned both carried so the UI can draw the curve.
    """
    resolved = resolved or default_resolved_calendar()
    scope_total = _d(scope_total)
    points: List[BurnPoint] = []
    prev_actual = Decimal('0')
    prev_date = None
    for row in bucket_totals:
        d = row['date']
        planned = _d(row.get('planned'))
        actual = _d(row.get('actual'))
        if prev_date is not None:
            span = working_days_between(prev_date, d, resolved) - 1
            velocity = ((actual - prev_actual) / Decimal(span)) if span > 0 else Decimal('0')
        else:
            velocity = Decimal('0')
        remaining = scope_total - actual
        points.append(BurnPoint(
            as_of_date=d,
            planned_value=planned.quantize(_Q4),
            actual_value=actual.quantize(_Q4),
            scope_total=scope_total.quantize(_Q4),
            remaining=remaining.quantize(_Q4),
            velocity=velocity.quantize(_Q4),
        ))
        prev_actual, prev_date = actual, d
    return points


def overall_velocity(progress_points, resolved: ResolvedCalendar = None) -> Decimal:
    """Average progress-fraction velocity per working day from a (date, fraction) series."""
    resolved = resolved or default_resolved_calendar()
    pts = sorted(progress_points, key=lambda p: p[0])
    if len(pts) < 2:
        return Decimal('0')
    span = working_days_between(pts[0][0], pts[-1][0], resolved) - 1
    if span <= 0:
        return Decimal('0')
    return (_d(pts[-1][1]) - _d(pts[0][1])) / Decimal(span)
