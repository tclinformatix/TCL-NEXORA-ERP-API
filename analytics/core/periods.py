"""
Date-range arithmetic shared by every ERP analytics provider.

Kept byte-compatible with `TCL HRM API/dashboard/core/periods.py` on purpose,
for the same reason `params.py` is: the two services answer the same query
parameters for the same dashboard, and a bucket boundary that disagreed between
them would put the HR tab's March and the Finance tab's March on different
axes. If you change one, change both.

Pure functions of dates only -- no model imports, no settings, nothing
ERP-specific. That is what makes the duplication safe rather than a fork
waiting to happen.

Two behaviours are worth stating because they are load-bearing here:

  * `iter_buckets` emits EVERY bucket in the window, including empty ones. A
    cash-flow chart with a missing month reads as a month of no movement, which
    is the opposite of the truth when it means nothing was posted -- and on a
    ledger those are very different findings.
  * `previous_range` compares equal LENGTHS, not equal calendar units. A 10-day
    custom range compares against the preceding 10 days; comparing a partial
    month against a whole one is the classic way to invent a trend.
"""
from calendar import monthrange
from datetime import date, timedelta

DAILY = 'daily'
WEEKLY = 'weekly'
MONTHLY = 'monthly'
QUARTERLY = 'quarterly'
YEARLY = 'yearly'

PERIOD_TYPES = (DAILY, WEEKLY, MONTHLY, QUARTERLY, YEARLY)

# Granularity is how a series is bucketed, which is not the same question as
# what range it covers -- a yearly range is normally bucketed by month.
GRANULARITIES = ('day', 'week', 'month', 'quarter', 'year')


def date_range(target_date, period_type=MONTHLY):
    """
    The (start, end) dates of the `period_type` containing `target_date`.

    Both ends are inclusive, matching how `GLQuery` already filters
    (`entry__date__gte` / `entry__date__lte`).
    """
    if period_type == DAILY:
        return target_date, target_date

    if period_type == WEEKLY:
        start = target_date - timedelta(days=target_date.weekday())
        return start, start + timedelta(days=6)

    if period_type == MONTHLY:
        start = target_date.replace(day=1)
        last_day = monthrange(target_date.year, target_date.month)[1]
        return start, target_date.replace(day=last_day)

    if period_type == QUARTERLY:
        first_month = 3 * ((target_date.month - 1) // 3) + 1
        last_month = first_month + 2
        start = date(target_date.year, first_month, 1)
        last_day = monthrange(target_date.year, last_month)[1]
        return start, date(target_date.year, last_month, last_day)

    if period_type == YEARLY:
        return date(target_date.year, 1, 1), date(target_date.year, 12, 31)

    raise ValueError(
        f"Unknown period type: {period_type!r}. Expected one of {PERIOD_TYPES}."
    )


def previous_range(start, end):
    """
    The comparison window immediately before (start, end), of the same length.

    Used for every "vs previous period" delta. Length rather than calendar unit
    -- see the module docstring.
    """
    span = (end - start).days
    previous_end = start - timedelta(days=1)
    return previous_end - timedelta(days=span), previous_end


def period_description(target_date, period_type=MONTHLY):
    """Human-readable label for the period containing `target_date`."""
    if period_type == DAILY:
        return target_date.strftime('%B %d, %Y')
    if period_type == WEEKLY:
        start, end = date_range(target_date, WEEKLY)
        return f"Week of {start.strftime('%B %d')} - {end.strftime('%B %d, %Y')}"
    if period_type == MONTHLY:
        return target_date.strftime('%B %Y')
    if period_type == QUARTERLY:
        return f"Q{(target_date.month - 1) // 3 + 1} {target_date.year}"
    if period_type == YEARLY:
        return target_date.strftime('%Y')
    raise ValueError(
        f"Unknown period type: {period_type!r}. Expected one of {PERIOD_TYPES}."
    )


def range_description(start, end):
    """Label for an arbitrary range, collapsing to the period name where it matches one."""
    if start == end:
        return start.strftime('%B %d, %Y')
    for period in (MONTHLY, QUARTERLY, YEARLY):
        if (start, end) == date_range(start, period):
            return period_description(start, period)
    if start.year == end.year:
        return f"{start.strftime('%b %d')} - {end.strftime('%b %d, %Y')}"
    return f"{start.strftime('%b %d, %Y')} - {end.strftime('%b %d, %Y')}"


def resolve_range(date_from=None, date_to=None, period_type=None, today=None):
    """
    Collapse the three ways a caller can express a window into one (start, end).

    Precedence: an explicit `date_from` + `date_to` pair wins; then a period
    shorthand around today; then the current month. A half-open pair (only one
    end given) fills the other end from the period containing it, so
    `?date_from=2026-03-05` means "March 5th to the end of March", not "March
    5th to whenever".
    """
    today = today or date.today()

    if date_from and date_to:
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        return date_from, date_to

    period_type = period_type or MONTHLY
    if date_from:
        return date_from, date_range(date_from, period_type)[1]
    if date_to:
        return date_range(date_to, period_type)[0], date_to
    return date_range(today, period_type)


def default_granularity(start, end):
    """
    A sensible bucket size for a series over (start, end).

    Chosen by span rather than by the requested period, because a custom range
    has no period. The thresholds keep a series between roughly 7 and 60 points
    -- fewer reads as noise, more is unreadable on a dashboard card.
    """
    days = (end - start).days + 1
    if days <= 31:
        return 'day'
    if days <= 120:
        return 'week'
    if days <= 400:
        return 'month'
    if days <= 1200:
        return 'quarter'
    return 'year'


def iter_buckets(start, end, granularity):
    """
    Yield (bucket_start, bucket_end) covering (start, end), clipped to it.

    Every bucket in the window is emitted, including empty ones -- see the
    module docstring.
    """
    if granularity not in GRANULARITIES:
        raise ValueError(
            f"Unknown granularity: {granularity!r}. Expected one of {GRANULARITIES}."
        )

    cursor = start
    while cursor <= end:
        if granularity == 'day':
            bucket_end = cursor
        elif granularity == 'week':
            bucket_end = cursor + timedelta(days=6 - cursor.weekday())
        elif granularity == 'month':
            bucket_end = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
        elif granularity == 'quarter':
            bucket_end = date_range(cursor, QUARTERLY)[1]
        else:
            bucket_end = date(cursor.year, 12, 31)

        yield cursor, min(bucket_end, end)
        cursor = bucket_end + timedelta(days=1)


def bucket_label(bucket_start, granularity):
    """The x-axis label for a bucket produced by `iter_buckets`."""
    if granularity == 'day':
        return bucket_start.strftime('%Y-%m-%d')
    if granularity == 'week':
        return bucket_start.strftime('%G-W%V')
    if granularity == 'month':
        return bucket_start.strftime('%Y-%m')
    if granularity == 'quarter':
        return f"{bucket_start.year}-Q{(bucket_start.month - 1) // 3 + 1}"
    return str(bucket_start.year)


def bucket_display(bucket_start, granularity):
    """
    A human label for the same bucket, for a chart axis or a tooltip.

    Separate from `bucket_label` because the two are read by different
    audiences: `bucket_label` is the stable machine key a chart series is
    grouped on and a URL can carry, while this is what a person sees. Emitting
    both means the frontend never has to parse the key back into a date to
    print it -- the mistake that put "2026-W07" on an axis.
    """
    if granularity == 'day':
        return bucket_start.strftime('%d %b')
    if granularity == 'week':
        return f"w/c {bucket_start.strftime('%d %b')}"
    if granularity == 'month':
        return bucket_start.strftime('%b %Y')
    if granularity == 'quarter':
        return f"Q{(bucket_start.month - 1) // 3 + 1} {bucket_start.year}"
    return str(bucket_start.year)
