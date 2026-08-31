"""
Aggregations shared by more than one project report.

Anything here is arithmetic *over* the querysets in ``project_scope`` — never a
new source of truth. Where an engine already owns a number (EVM in
``engine_core.evm.metrics``, budget variance in ``BudgetVariance``, project
health in ``engine_core.dashboard``), the report reads that engine rather than
recomputing it here; what lives in this module is only the summing, netting and
period-bucketing that the section spec needs and the ORM does not give directly.

The point of putting it here rather than in each report is tie-out: the P&L, the
cost ledger and the cost summary must agree to the last decimal, which they only
do if they net debit against credit the same way.
"""

from collections import OrderedDict
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db.models import DecimalField, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth, TruncWeek, TruncDay

ZERO = Decimal('0')

#: Account types whose natural balance is a credit — revenue rises on the credit
#: side, so its "amount" is ``credit - debit``.
REVENUE_ACCOUNT_TYPES = ('REVENUE', 'INCOME')
#: Account types whose natural balance is a debit — cost rises on the debit side.
COST_ACCOUNT_TYPES = ('EXPENSE', 'EXPENDITURE')

_MONEY = DecimalField(max_digits=20, decimal_places=3)


def dec(value, default=ZERO):
    if value is None or value == '':
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return default


def pct(numerator, denominator, decimals=2):
    """Percentage, with a zero denominator giving 0 rather than raising. Callers
    that need "no basis" distinguished from "zero result" should check the
    denominator themselves — the reports that do say so in a note."""
    denominator = dec(denominator)
    if denominator == ZERO:
        return ZERO
    return (dec(numerator) / denominator * 100).quantize(Decimal(10) ** -decimals)


def net_debit(aggregate):
    """``debit - credit`` from an ``aggregate(debit=Sum(...), credit=Sum(...))``."""
    return dec(aggregate.get('debit')) - dec(aggregate.get('credit'))


def net_credit(aggregate):
    return dec(aggregate.get('credit')) - dec(aggregate.get('debit'))


def _sum_pair():
    return {
        'debit': Coalesce(Sum('debit'), Value(ZERO), output_field=_MONEY),
        'credit': Coalesce(Sum('credit'), Value(ZERO), output_field=_MONEY),
    }


def gl_totals(lines):
    """``(debit, credit, net_debit)`` over a ``JournalLine`` queryset."""
    aggregate = lines.aggregate(**_sum_pair())
    return dec(aggregate['debit']), dec(aggregate['credit']), net_debit(aggregate)


def by_account(lines, natural='debit'):
    """
    One row per account: code, name, type, debit, credit and the signed amount
    on that account's natural side. Ordered by amount, largest first — which is
    what a pareto of cost wants.
    """
    rows = lines.values(
        'account__id', 'account__code', 'account__name', 'account__account_type',
    ).annotate(**_sum_pair()).order_by()
    out = []
    for row in rows:
        amount = net_credit(row) if natural == 'credit' else net_debit(row)
        out.append({
            'account_id': str(row['account__id']),
            'account_code': row['account__code'] or '',
            'account_name': row['account__name'] or '',
            'account_type': row['account__account_type'] or '',
            'debit': dec(row['debit']),
            'credit': dec(row['credit']),
            'amount': amount,
        })
    out.sort(key=lambda r: r['amount'], reverse=True)
    return out


def by_cost_center(lines, natural='debit'):
    rows = lines.values(
        'cost_center__id', 'cost_center__cost_center_name', 'cost_center__center_kind',
    ).annotate(**_sum_pair()).order_by()
    out = [{
        'cost_center_id': str(row['cost_center__id']),
        'cost_center': row['cost_center__cost_center_name'] or '—',
        'kind': row['cost_center__center_kind'] or '',
        'amount': net_credit(row) if natural == 'credit' else net_debit(row),
    } for row in rows]
    out.sort(key=lambda r: r['amount'], reverse=True)
    return out


def by_account_type(lines):
    rows = lines.values('account__account_type').annotate(**_sum_pair()).order_by()
    out = []
    for row in rows:
        account_type = row['account__account_type'] or '—'
        natural = 'credit' if account_type in REVENUE_ACCOUNT_TYPES else 'debit'
        out.append({
            'account_type': account_type,
            'amount': net_credit(row) if natural == 'credit' else net_debit(row),
        })
    out.sort(key=lambda r: r['amount'], reverse=True)
    return out


# ── period bucketing ─────────────────────────────────────────────────────────

_TRUNC = {'day': TruncDay, 'week': TruncWeek, 'month': TruncMonth}
_LABEL = {'day': '%d %b %Y', 'week': 'w/c %d %b %Y', 'month': '%b %Y'}


def period_series(queryset, date_field, value_fields, period='month'):
    """
    ``[{'period': '<label>', 'period_date': date, <value_field>: Decimal, …}]``,
    one row per bucket in ascending date order.

    ``value_fields`` maps an output key to the model field to sum, so one pass
    can produce several series (inflow and outflow, debit and credit) that stay
    aligned on the same buckets — which is what a plan-vs-actual line chart
    needs to be readable.
    """
    trunc = _TRUNC.get(period, TruncMonth)
    annotations = {
        key: Coalesce(Sum(field), Value(ZERO), output_field=_MONEY)
        for key, field in value_fields.items()
    }
    rows = queryset.annotate(_bucket=trunc(date_field)).values('_bucket').annotate(
        **annotations).order_by('_bucket')
    pattern = _LABEL.get(period, '%b %Y')
    out = []
    for row in rows:
        bucket = row['_bucket']
        if bucket is None:
            continue
        bucket = bucket.date() if hasattr(bucket, 'date') else bucket
        out.append({
            'period': bucket.strftime(pattern),
            'period_date': bucket,
            **{key: dec(row[key]) for key in value_fields},
        })
    return out


def merge_series(*series_with_keys, label_key='period'):
    """
    Align several :func:`period_series` results onto one set of buckets, so a
    grouped/stacked chart never mis-pairs a plan bucket with an actual bucket
    that happens to sit at the same index. Buckets missing from one series are
    filled with zero rather than dropped — an actual with no plan is exactly the
    variance a cashflow report exists to show.
    """
    merged = OrderedDict()
    all_keys = []
    for series, keys in series_with_keys:
        all_keys.extend(keys)
        for row in series:
            bucket = row['period_date']
            entry = merged.setdefault(bucket, {label_key: row[label_key],
                                               'period_date': bucket})
            for key in keys:
                entry[key] = dec(row.get(key))
    for entry in merged.values():
        for key in all_keys:
            entry.setdefault(key, ZERO)
    return [merged[bucket] for bucket in sorted(merged)]


def running_total(rows, source_key, target_key):
    """Add a cumulative column in place — the S-curve every progress and
    cashflow chart is drawn from."""
    total = ZERO
    for row in rows:
        total += dec(row.get(source_key))
        row[target_key] = total
    return rows


# ── generic grouping ─────────────────────────────────────────────────────────

def sum_by(queryset, group_fields, value_fields, labels=None):
    """
    ``values(*group_fields).annotate(Sum(...))`` with Decimal coercion and blank
    handling, returned as plain dicts the section spec can consume directly.
    """
    annotations = {
        key: Coalesce(Sum(field), Value(ZERO), output_field=_MONEY)
        for key, field in value_fields.items()
    }
    rows = queryset.values(*group_fields).annotate(**annotations).order_by()
    labels = labels or {}
    out = []
    for row in rows:
        entry = {}
        for field in group_fields:
            entry[labels.get(field, field)] = row[field] if row[field] is not None else '—'
        for key in value_fields:
            entry[key] = dec(row[key])
        out.append(entry)
    return out


def top_n(rows, key, limit=10, other_label='Others'):
    """Largest ``limit`` rows with the remainder folded into one 'Others' row —
    a chart of 400 items is unreadable, and silently truncating loses the total."""
    ordered = sorted(rows, key=lambda r: dec(r.get(key)), reverse=True)
    if len(ordered) <= limit:
        return ordered
    head, tail = ordered[:limit], ordered[limit:]
    other = {k: (other_label if isinstance(v, str) else ZERO)
             for k, v in ordered[0].items()}
    for row in tail:
        for k, v in row.items():
            if isinstance(v, Decimal):
                other[k] = dec(other.get(k)) + v
    return head + [other]


def elapsed_pct(start, end, as_of=None):
    """How far through its planned window a project is, in percent — the
    schedule counterpart to percent-complete. ``None`` when either date is
    missing, so a report can say "unknown" instead of implying 0%."""
    if not start or not end:
        return None
    as_of = as_of or date.today()
    span = (end - start).days
    if span <= 0:
        return Decimal('100')
    done = (as_of - start).days
    return max(ZERO, min(Decimal('100'), pct(done, span)))
