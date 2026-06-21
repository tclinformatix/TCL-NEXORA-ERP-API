"""
Cashflow time-phasing (pure). Spreads each cost item evenly across the period
buckets (week/month/quarter) its task spans, then the service nets inflows and
runs a cumulative balance.
"""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')


def _q(value):
    return Decimal(value or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def bucket_key(d: date, period: str) -> date:
    """Floor a date to the start of its bucket."""
    if period == 'week':
        return d - timedelta(days=d.weekday())  # Monday
    if period == 'quarter':
        q_month = ((d.month - 1) // 3) * 3 + 1
        return date(d.year, q_month, 1)
    return date(d.year, d.month, 1)  # month (default)


def _next_bucket(b: date, period: str) -> date:
    if period == 'week':
        return b + timedelta(days=7)
    if period == 'quarter':
        month = b.month + 3
        year = b.year + (month - 1) // 12
        return date(year, (month - 1) % 12 + 1, 1)
    month = b.month + 1
    year = b.year + (month - 1) // 12
    return date(year, (month - 1) % 12 + 1, 1)


def iter_buckets(start: date, end: date, period: str):
    """Yield the bucket-start dates spanning [start, end] (inclusive)."""
    if end < start:
        end = start
    b = bucket_key(start, period)
    last = bucket_key(end, period)
    while b <= last:
        yield b
        b = _next_bucket(b, period)


def time_phase_costs(items, period='month'):
    """
    ``items``: iterable of {amount, start, end, cost_type}. Each amount is split
    evenly across the buckets its [start, end] spans. Returns a sorted list of
    {bucket_date, outflow} dicts (cost_type is collapsed into the outflow total).
    """
    totals = {}
    for item in items:
        amount = Decimal(item.get('amount') or 0)
        if not amount:
            continue
        start = item.get('start')
        end = item.get('end') or start
        if not start:
            continue
        buckets = list(iter_buckets(start, end, period))
        share = amount / len(buckets)
        for b in buckets:
            totals[b] = totals.get(b, Decimal('0')) + share
    return [{'bucket_date': b, 'outflow': _q(totals[b])} for b in sorted(totals)]
