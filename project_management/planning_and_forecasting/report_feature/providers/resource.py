"""
Phase 9 · Part 5 — Resource category providers.

Utilisation/capacity/availability reports read the Phase-2 facts
(``ResourceUtilisationFact``, ``CapacityBucket``, ``ResourceAvailability``) scoped
by company (``Resource.company``). Same facts the dashboard resource section reads.
"""

from ...models import Resource, ResourceUtilisationFact, CapacityBucket, ResourceAvailability
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}

# Default thresholds (overridable via params); align with the dashboard resource section.
OVER_PCT = 100
UNDER_PCT = 50


def _latest_utilisation(company_id):
    """Latest ResourceUtilisationFact per company resource → {resource: fact}."""
    resources = Resource.objects.filter(company_id=company_id)
    out = {}
    for r in resources:
        fact = r.utilisation_facts.order_by('-period_date').first()
        if fact:
            out[r] = fact
    return out


def _util_rows(company_id):
    rows = []
    for resource, fact in _latest_utilisation(company_id).items():
        rows.append({
            'resource': resource.name, 'resource_type': resource.resource_type,
            'period_date': C.isodate(fact.period_date),
            'available_hours': C.dec(fact.available_hours),
            'allocated_hours': C.dec(fact.allocated_hours),
            'utilisation_pct': C.dec(fact.utilisation_pct),
        })
    return rows


def _util_columns():
    return [
        {'key': 'resource', 'label': 'Resource', 'type': 'string'},
        {'key': 'resource_type', 'label': 'Type', 'type': 'string'},
        {'key': 'period_date', 'label': 'Period', 'type': 'date'},
        {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
        {'key': 'allocated_hours', 'label': 'Allocated (h)', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
    ]


@register('resource_utilisation', 'Resource Utilisation', 'resource',
          description="Latest utilisation % per resource with average / overallocation / bench.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def resource_utilisation(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    rows = _util_rows(company_id)
    pcts = [float(r['utilisation_pct']) for r in rows if r['utilisation_pct'] is not None]
    avg = round(sum(pcts) / len(pcts), 2) if pcts else None
    over = sum(1 for p in pcts if p > OVER_PCT)
    bench = sum(1 for p in pcts if p < UNDER_PCT)
    return {'columns': _util_columns(), 'rows': rows,
            'summary': {'resource_count': len(rows), 'avg_utilisation': avg,
                        'overallocation_count': over, 'bench_count': bench},
            'meta': {'company_id': str(company_id), 'title': 'Resource Utilisation'}}


@register('over_allocation', 'Over-Allocation Report', 'resource',
          description="Resources whose latest utilisation exceeds the overallocation threshold.",
          params_schema={'company_id': _COMPANY,
                         'threshold': {'type': 'number', 'required': False, 'label': 'Over % (default 100)'}},
          required_permission='resource-planning.view')
def over_allocation(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    threshold = float(params.get('threshold') or OVER_PCT)
    rows = [r for r in _util_rows(company_id)
            if r['utilisation_pct'] is not None and float(r['utilisation_pct']) > threshold]
    return {'columns': _util_columns(), 'rows': rows,
            'summary': {'over_count': len(rows), 'threshold': threshold},
            'meta': {'company_id': str(company_id), 'title': 'Over-Allocation'}}


@register('under_utilisation', 'Under-Utilisation Report', 'resource',
          description="Resources whose latest utilisation is below the bench threshold.",
          params_schema={'company_id': _COMPANY,
                         'threshold': {'type': 'number', 'required': False, 'label': 'Under % (default 50)'}},
          required_permission='resource-planning.view')
def under_utilisation(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    threshold = float(params.get('threshold') or UNDER_PCT)
    rows = [r for r in _util_rows(company_id)
            if r['utilisation_pct'] is not None and float(r['utilisation_pct']) < threshold]
    return {'columns': _util_columns(), 'rows': rows,
            'summary': {'under_count': len(rows), 'threshold': threshold},
            'meta': {'company_id': str(company_id), 'title': 'Under-Utilisation'}}


@register('capacity_forecast', 'Capacity Forecast', 'resource',
          description="Available vs demand hours per period from capacity buckets.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def capacity_forecast(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    buckets = (CapacityBucket.objects.filter(plan__company_id=company_id)
               .order_by('bucket_date'))
    agg = {}
    for b in buckets:
        key = b.bucket_date
        a = agg.setdefault(key, {'available': 0.0, 'demand': 0.0})
        a['available'] += float(b.available_hours or 0)
        a['demand'] += float(b.demand_hours or 0)
    rows = [{'bucket_date': C.isodate(d), 'available_hours': str(round(v['available'], 3)),
             'demand_hours': str(round(v['demand'], 3)),
             'net_hours': str(round(v['available'] - v['demand'], 3))}
            for d, v in sorted(agg.items())]
    return {
        'columns': [
            {'key': 'bucket_date', 'label': 'Period', 'type': 'date'},
            {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
            {'key': 'demand_hours', 'label': 'Demand (h)', 'type': 'number'},
            {'key': 'net_hours', 'label': 'Net (h)', 'type': 'number'},
        ],
        'rows': rows,
        'summary': {'periods': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Capacity Forecast'},
    }


@register('availability_report', 'Availability Report', 'resource',
          description="Per-resource available hours over a date window (default: from today).",
          params_schema={'company_id': _COMPANY,
                         'date_from': {'type': 'date', 'required': False, 'label': 'From'},
                         'date_to': {'type': 'date', 'required': False, 'label': 'To'}},
          required_permission='resource-planning.view')
def availability_report(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = ResourceAvailability.objects.filter(resource__company_id=company_id).select_related('resource')
    date_from = params.get('date_from')
    date_to = params.get('date_to')
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    qs = qs.order_by('resource__name', 'date')
    rows = [{'resource': a.resource.name, 'date': C.isodate(a.date),
             'available_hours': C.dec(a.available_hours), 'reason': getattr(a, 'reason', None)}
            for a in qs]
    return {
        'columns': [
            {'key': 'resource', 'label': 'Resource', 'type': 'string'},
            {'key': 'date', 'label': 'Date', 'type': 'date'},
            {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
            {'key': 'reason', 'label': 'Reason', 'type': 'string'},
        ],
        'rows': rows,
        'summary': {'rows': len(rows)},
        'meta': {'company_id': str(company_id), 'title': 'Availability'},
    }
