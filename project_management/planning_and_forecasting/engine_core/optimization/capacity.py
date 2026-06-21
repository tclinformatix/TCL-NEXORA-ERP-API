"""
Capacity, utilisation and conflict computation (Phase 2 · Part 3).

Pure functions over DTOs / plain dicts — no I/O. The calling service supplies
availability and assignment data (already loaded) and persists the results
(CapacityBucket / ResourceUtilisationFact / ResourceConflict).

Demand model: a resource's per-day demand from an assignment is
``capacity_per_day × allocation_percentage / 100`` for each day in the
assignment window (or an explicit ``hours_per_day`` if supplied).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple


def _q2(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def daterange(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


# ---------------- capacity ----------------
@dataclass
class CapacityBucketDTO:
    bucket_date: date
    available_hours: Decimal
    demand_hours: Decimal
    allocation_pct: Decimal
    overallocation_hours: Decimal


def compute_capacity(available_by_date: Dict[date, Decimal],
                     demand_by_date: Dict[date, Decimal]) -> List[CapacityBucketDTO]:
    """One bucket per day present in either map."""
    days = sorted(set(available_by_date) | set(demand_by_date))
    buckets = []
    for d in days:
        avail = Decimal(available_by_date.get(d, 0) or 0)
        demand = Decimal(demand_by_date.get(d, 0) or 0)
        if avail > 0:
            alloc_pct = _q2(demand / avail * 100)
        else:
            alloc_pct = Decimal('0.00') if demand == 0 else Decimal('100.00')
        over = demand - avail
        buckets.append(CapacityBucketDTO(
            d, avail, demand, alloc_pct, over if over > 0 else Decimal('0')))
    return buckets


# ---------------- utilisation ----------------
def compute_utilisation(available_hours, allocated_hours, actual_hours=0, billable_hours=0) -> dict:
    avail = Decimal(available_hours or 0)
    alloc = Decimal(allocated_hours or 0)
    util = _q2(alloc / avail * 100) if avail > 0 else Decimal('0.00')
    bench = avail - alloc
    return {
        'available_hours': avail,
        'allocated_hours': alloc,
        'actual_hours': Decimal(actual_hours or 0),
        'utilisation_pct': util,
        'billable_hours': Decimal(billable_hours or 0),
        'bench_hours': bench if bench > 0 else Decimal('0'),
    }


# ---------------- cost resolution ----------------
def resolve_rate(rates, on_date: date, rate_type: str = 'standard'):
    """
    Pick the effective rate for ``on_date``. ``rates`` is any iterable of objects
    exposing ``rate_type``, ``effective_from``, ``effective_to`` (None = open),
    ``hourly_rate``. Prefers the requested ``rate_type``, falling back to any
    rate whose window covers the date; ties broken by the latest effective_from.
    """
    def _covers(r):
        return r.effective_from <= on_date and (r.effective_to is None or r.effective_to >= on_date)

    typed = [r for r in rates if r.rate_type == rate_type and _covers(r)]
    candidates = typed or [r for r in rates if _covers(r)]
    if not candidates:
        return None
    return max(candidates, key=lambda r: r.effective_from)


# ---------------- conflict detection ----------------
@dataclass
class ConflictDTO:
    conflict_type: str
    period_start: date
    period_end: date
    severity: str
    detail: dict = field(default_factory=dict)


def build_demand(assignments, capacity_per_day) -> Tuple[Dict[date, Decimal], Dict[date, int]]:
    """Per-day hard-booking demand hours + count of overlapping hard bookings."""
    demand = defaultdict(lambda: Decimal('0'))
    hard_count = defaultdict(int)
    cap = Decimal(capacity_per_day or 0)
    for a in assignments:
        if a.get('booking_type') != 'hard' or a.get('status') == 'released':
            continue
        start, end = a.get('from'), a.get('to')
        if not start or not end:
            continue
        per_day = a.get('hours_per_day')
        per_day = Decimal(per_day) if per_day is not None else cap * Decimal(a.get('allocation_percentage', 100)) / 100
        for d in daterange(start, end):
            demand[d] += per_day
            hard_count[d] += 1
    return demand, hard_count


def detect_conflicts(assignments, availability_by_date: Dict[date, Tuple[Decimal, str]],
                     capacity_per_day) -> List[ConflictDTO]:
    """
    Detect overallocation, double-booking and leave/maintenance clashes for one
    resource. ``availability_by_date`` maps a date to ``(available_hours, reason)``.
    """
    demand, hard_count = build_demand(assignments, capacity_per_day)
    cap = Decimal(capacity_per_day or 0)

    over, double, leave, maint = [], [], [], []
    for d, dem in demand.items():
        avail_hours, reason = availability_by_date.get(d, (cap, 'working'))
        if dem > Decimal(avail_hours):
            over.append((d, float(dem), float(avail_hours)))
        if hard_count[d] > 1:
            double.append((d, hard_count[d]))
        if dem > 0 and reason == 'leave':
            leave.append(d)
        if dem > 0 and reason == 'maintenance':
            maint.append(d)

    conflicts = []
    if over:
        dates = sorted(x[0] for x in over)
        sev = 'high' if any(x[1] > x[2] * 1.5 for x in over) else 'medium'
        detail_days = [[d.isoformat(), dem, avail] for d, dem, avail in over]
        conflicts.append(ConflictDTO('overallocation', dates[0], dates[-1], sev, {'days': detail_days}))
    if double:
        dates = sorted(x[0] for x in double)
        conflicts.append(ConflictDTO('double_booking', dates[0], dates[-1], 'high',
                                     {'days': [(d.isoformat(), n) for d, n in double]}))
    if leave:
        leave.sort()
        conflicts.append(ConflictDTO('leave_clash', leave[0], leave[-1], 'high',
                                     {'days': [d.isoformat() for d in leave]}))
    if maint:
        maint.sort()
        conflicts.append(ConflictDTO('maintenance_clash', maint[0], maint[-1], 'medium',
                                     {'days': [d.isoformat() for d in maint]}))
    return conflicts
