"""
Phase 9 · Part 5 — Resource category providers.

Utilisation/capacity/availability reports read the Phase-2 facts
(``ResourceUtilisationFact``, ``CapacityBucket``, ``ResourceAvailability``) scoped
by company (``Resource.company``). Same facts the dashboard resource section reads.
"""

from ...models import (Resource, ResourceUtilisationFact, CapacityBucket, ResourceAvailability,
                       EquipmentLog, Team, Skill)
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


@register('equipment_utilisation', 'Equipment Utilisation', 'resource',
          description="Plant & machinery working / idle / breakdown hours, fuel and hire cost "
                      "from the Phase-11 equipment log.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'date_from': {'type': 'date', 'required': False, 'label': 'From'},
                         'date_to': {'type': 'date', 'required': False, 'label': 'To'}},
          required_permission='construction-site.view')
def equipment_utilisation(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = EquipmentLog.objects.filter(company_id=company_id).select_related('resource')
    scope_ref = params.get('scope_ref')
    if scope_ref:
        qs = qs.filter(project=C.resolve_project(scope_ref, user_companies))
    date_from, date_to = params.get('date_from'), params.get('date_to')
    if date_from:
        qs = qs.filter(log_date__gte=date_from)
    if date_to:
        qs = qs.filter(log_date__lte=date_to)
    cols = [
        {'key': 'resource', 'label': 'Equipment', 'type': 'string'},
        {'key': 'days_logged', 'label': 'Days Logged', 'type': 'number'},
        {'key': 'working_hours', 'label': 'Working (h)', 'type': 'number'},
        {'key': 'idle_hours', 'label': 'Idle (h)', 'type': 'number'},
        {'key': 'breakdown_hours', 'label': 'Breakdown (h)', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'fuel_qty', 'label': 'Fuel Qty', 'type': 'number'},
        {'key': 'fuel_cost', 'label': 'Fuel Cost', 'type': 'number'},
        {'key': 'hire_cost', 'label': 'Hire Cost', 'type': 'number'},
    ]
    agg = {}
    for log in qs:
        # A log whose resource row was cleared still recorded hours on site.
        key = log.resource.name if log.resource else (log.location_ref or '(unassigned)')
        a = agg.setdefault(key, {'days': set(), 'working': 0.0, 'idle': 0.0, 'breakdown': 0.0,
                                 'fuel_qty': 0.0, 'fuel_cost': 0.0, 'hire_cost': 0.0})
        a['days'].add(log.log_date)
        a['working'] += float(log.working_hours or 0)
        a['idle'] += float(log.idle_hours or 0)
        a['breakdown'] += float(log.breakdown_hours or 0)
        a['fuel_qty'] += float(log.fuel_qty or 0)
        a['fuel_cost'] += float(log.fuel_cost or 0)
        a['hire_cost'] += float(log.hire_cost or 0)
    if not agg:
        return C.empty(cols, 'No equipment logged in this window.',
                       company_id=str(company_id), title='Equipment Utilisation')
    rows = []
    for name, v in sorted(agg.items(), key=lambda kv: -kv[1]['working']):
        manned = v['working'] + v['idle'] + v['breakdown']
        rows.append({'resource': name, 'days_logged': len(v['days']),
                     'working_hours': str(round(v['working'], 3)),
                     'idle_hours': str(round(v['idle'], 3)),
                     'breakdown_hours': str(round(v['breakdown'], 3)),
                     # No hours at all is not 0% utilisation — there is nothing to divide.
                     'utilisation_pct': str(round(v['working'] / manned * 100, 2)) if manned else None,
                     'fuel_qty': str(round(v['fuel_qty'], 3)),
                     'fuel_cost': str(round(v['fuel_cost'], 3)),
                     'hire_cost': str(round(v['hire_cost'], 3))})
    tot_work = sum(v['working'] for v in agg.values())
    tot_idle = sum(v['idle'] for v in agg.values())
    tot_break = sum(v['breakdown'] for v in agg.values())
    tot_manned = tot_work + tot_idle + tot_break
    return {
        'columns': cols,
        'rows': rows,
        'summary': {
            'equipment_count': len(rows),
            'working_hours': str(round(tot_work, 3)),
            'idle_hours': str(round(tot_idle, 3)),
            'breakdown_hours': str(round(tot_break, 3)),
            'utilisation_pct': str(round(tot_work / tot_manned * 100, 2)) if tot_manned else None,
            'breakdown_pct': str(round(tot_break / tot_manned * 100, 2)) if tot_manned else None,
            'fuel_cost': str(round(sum(v['fuel_cost'] for v in agg.values()), 3)),
            'hire_cost': str(round(sum(v['hire_cost'] for v in agg.values()), 3)),
        },
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref,
                 'title': 'Equipment Utilisation'},
    }


# ---------------------------------------------------------------------------
# Workload by grouping
#
# ``utilisation_report`` answers it per resource. These two answer the same
# question grouped the two ways people actually plan staffing — by team and by
# skill — off the same ``ResourceUtilisationFact`` rows, so the totals reconcile.
# ---------------------------------------------------------------------------

def _fact_totals(facts):
    """Sum a set of latest-utilisation facts into the shape both groupings report."""
    available = sum(float(f.available_hours or 0) for f in facts)
    allocated = sum(float(f.allocated_hours or 0) for f in facts)
    actual = sum(float(f.actual_hours or 0) for f in facts)
    return available, allocated, actual


def _util_pct(allocated, available):
    # No available hours is not 0% utilisation — there is nothing to divide by.
    return str(round(allocated / available * 100, 2)) if available else None


@register('team_workload', 'Team Workload', 'resource',
          description="Allocated vs available hours per team, from each member's latest utilisation fact.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def team_workload(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    latest = _latest_utilisation(company_id)          # {Resource: fact}
    by_resource = {r.pk: f for r, f in latest.items()}
    cols = [
        {'key': 'team', 'label': 'Team', 'type': 'string'},
        {'key': 'code', 'label': 'Code', 'type': 'string'},
        {'key': 'members', 'label': 'Members', 'type': 'number'},
        {'key': 'members_measured', 'label': 'With Facts', 'type': 'number'},
        {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
        {'key': 'allocated_hours', 'label': 'Allocated (h)', 'type': 'number'},
        {'key': 'actual_hours', 'label': 'Actual (h)', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'overallocated', 'label': 'Overallocated', 'type': 'number'},
    ]
    teams = (Team.objects.filter(company_id=company_id, is_active=True)
             .prefetch_related('members__resource').order_by('name'))
    rows = []
    for team in teams:
        members = [m.resource for m in team.members.all()]
        facts = [by_resource[r.pk] for r in members if r.pk in by_resource]
        available, allocated, actual = _fact_totals(facts)
        rows.append({
            'team': team.name, 'code': team.code,
            'members': len(members), 'members_measured': len(facts),
            'available_hours': str(round(available, 3)),
            'allocated_hours': str(round(allocated, 3)),
            'actual_hours': str(round(actual, 3)),
            'utilisation_pct': _util_pct(allocated, available),
            'overallocated': sum(1 for f in facts if float(f.utilisation_pct or 0) > OVER_PCT),
        })
    if not rows:
        return C.empty(cols, 'No active teams in this company.',
                       company_id=str(company_id), title='Team Workload')
    tot_avail = sum(float(r['available_hours']) for r in rows)
    tot_alloc = sum(float(r['allocated_hours']) for r in rows)
    unmeasured = sum(r['members'] - r['members_measured'] for r in rows)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'teams': len(rows), 'members': sum(r['members'] for r in rows),
            'members_without_facts': unmeasured,
            'available_hours': str(round(tot_avail, 3)),
            'allocated_hours': str(round(tot_alloc, 3)),
            'utilisation_pct': _util_pct(tot_alloc, tot_avail),
            'teams_over': sum(1 for r in rows if r['utilisation_pct']
                              and float(r['utilisation_pct']) > OVER_PCT),
        },
        'meta': {'company_id': str(company_id), 'title': 'Team Workload'},
    }


@register('skill_utilisation', 'Skill Utilisation', 'resource',
          description="Bench depth and utilisation per skill, with the proficiency mix behind it.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def skill_utilisation(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    latest = _latest_utilisation(company_id)
    by_resource = {r.pk: f for r, f in latest.items()}
    cols = [
        {'key': 'skill', 'label': 'Skill', 'type': 'string'},
        {'key': 'category', 'label': 'Category', 'type': 'string'},
        {'key': 'resources', 'label': 'Resources', 'type': 'number'},
        {'key': 'certified', 'label': 'Certified', 'type': 'number'},
        {'key': 'avg_proficiency', 'label': 'Avg Proficiency', 'type': 'number'},
        {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
        {'key': 'allocated_hours', 'label': 'Allocated (h)', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
    ]
    skills = (Skill.objects.filter(company_id=company_id, is_active=True)
              .prefetch_related('resource_skills').order_by('name'))
    rows = []
    for skill in skills:
        holders = list(skill.resource_skills.all())
        if not holders:
            continue
        facts = [by_resource[h.resource_id] for h in holders if h.resource_id in by_resource]
        available, allocated, _actual = _fact_totals(facts)
        scores = [h.proficiency_score for h in holders if h.proficiency_score is not None]
        rows.append({
            'skill': skill.name, 'category': skill.category,
            'resources': len(holders),
            'certified': sum(1 for h in holders if h.certified),
            'avg_proficiency': str(round(sum(scores) / len(scores), 2)) if scores else None,
            'available_hours': str(round(available, 3)),
            'allocated_hours': str(round(allocated, 3)),
            'utilisation_pct': _util_pct(allocated, available),
        })
    if not rows:
        return C.empty(cols, 'No skills are held by any resource yet.',
                       company_id=str(company_id), title='Skill Utilisation')
    measured = [r for r in rows if r['utilisation_pct'] is not None]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'skills': len(rows),
            'skills_unmeasured': len(rows) - len(measured),
            'single_point_of_failure': sum(1 for r in rows if r['resources'] == 1),
            'scarcest_skill': min(rows, key=lambda r: r['resources'])['skill'],
            'most_utilised': (max(measured, key=lambda r: float(r['utilisation_pct']))['skill']
                              if measured else None),
        },
        'meta': {'company_id': str(company_id), 'title': 'Skill Utilisation'},
    }


@register('department_workload', 'Department Workload', 'resource',
          description="Allocated vs available hours per HRM department, from the resources "
                      "tagged to it and their latest utilisation facts.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def department_workload(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    latest = _latest_utilisation(company_id)
    cols = [
        {'key': 'department_ref', 'label': 'Department', 'type': 'string'},
        {'key': 'resources', 'label': 'Resources', 'type': 'number'},
        {'key': 'resources_measured', 'label': 'With Facts', 'type': 'number'},
        {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
        {'key': 'allocated_hours', 'label': 'Allocated (h)', 'type': 'number'},
        {'key': 'actual_hours', 'label': 'Actual (h)', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'overallocated', 'label': 'Overallocated', 'type': 'number'},
    ]
    # department_ref is the HRM department id; resources with none are their own bucket,
    # because "unassigned" is a real staffing gap, not a department called "".
    groups = {}
    for resource in Resource.objects.filter(company_id=company_id, status='active'):
        groups.setdefault(resource.department_ref or '(no department)', []).append(resource)
    if not groups:
        return C.empty(cols, 'No active resources in this company.',
                       company_id=str(company_id), title='Department Workload')
    rows = []
    for dept, resources in sorted(groups.items()):
        facts = [latest[r] for r in resources if r in latest]
        available, allocated, actual = _fact_totals(facts)
        rows.append({
            'department_ref': dept, 'resources': len(resources), 'resources_measured': len(facts),
            'available_hours': str(round(available, 3)),
            'allocated_hours': str(round(allocated, 3)),
            'actual_hours': str(round(actual, 3)),
            'utilisation_pct': _util_pct(allocated, available),
            'overallocated': sum(1 for f in facts if float(f.utilisation_pct or 0) > OVER_PCT),
        })
    tot_avail = sum(float(r['available_hours']) for r in rows)
    tot_alloc = sum(float(r['allocated_hours']) for r in rows)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'departments': len([r for r in rows if r['department_ref'] != '(no department)']),
            'resources': sum(r['resources'] for r in rows),
            'resources_without_department': next(
                (r['resources'] for r in rows if r['department_ref'] == '(no department)'), 0),
            'available_hours': str(round(tot_avail, 3)),
            'allocated_hours': str(round(tot_alloc, 3)),
            'utilisation_pct': _util_pct(tot_alloc, tot_avail),
        },
        'meta': {'company_id': str(company_id), 'title': 'Department Workload',
                 'department_ref_note': 'HRM department id; names resolve in the HRM directory'},
    }


@register('asset_usage', 'Asset Usage', 'resource',
          description="Run hours, fuel and current deployment per asset from the asset "
                      "management work logs.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'date_from': {'type': 'date', 'required': False, 'label': 'From'},
                         'date_to': {'type': 'date', 'required': False, 'label': 'To'}},
          required_permission='resource-planning.view')
def asset_usage(params, user_companies, request):
    from asset_management.models import Asset, AssetWorkLog, AssetFuelLog, AssetAssignment

    company_id = C.require(params, 'company_id')
    scope_ref = params.get('scope_ref')
    project = C.resolve_project(scope_ref, user_companies) if scope_ref else None
    date_from, date_to = params.get('date_from'), params.get('date_to')

    logs = AssetWorkLog.objects.filter(asset__company_id=company_id)
    fuel = AssetFuelLog.objects.filter(asset__company_id=company_id)
    if project:
        logs = logs.filter(project=project)
        # Fuel is logged against the asset, not the job, so it is only attributable
        # to a project through that asset's work logs.
        fuel = fuel.filter(asset__in=logs.values('asset'))
    if date_from:
        logs, fuel = logs.filter(work_date__gte=date_from), fuel.filter(fuel_date__gte=date_from)
    if date_to:
        logs, fuel = logs.filter(work_date__lte=date_to), fuel.filter(fuel_date__lte=date_to)

    cols = [
        {'key': 'asset_code', 'label': 'Asset Code', 'type': 'string'},
        {'key': 'asset', 'label': 'Asset', 'type': 'string'},
        {'key': 'status', 'label': 'Status', 'type': 'string'},
        {'key': 'days_worked', 'label': 'Days Worked', 'type': 'number'},
        {'key': 'run_hours', 'label': 'Run Hours', 'type': 'number'},
        {'key': 'avg_hours_per_day', 'label': 'Avg h/Day', 'type': 'number'},
        {'key': 'fuel_qty', 'label': 'Fuel Qty', 'type': 'number'},
        {'key': 'fuel_cost', 'label': 'Fuel Cost', 'type': 'number'},
        {'key': 'litres_per_hour', 'label': 'Fuel / Run Hour', 'type': 'number'},
        {'key': 'deployed_to', 'label': 'Deployed To', 'type': 'string'},
    ]
    usage = {}
    for log in logs.select_related('asset'):
        u = usage.setdefault(log.asset_id, {'asset': log.asset, 'days': set(), 'hours': 0.0,
                                            'fuel_qty': 0.0, 'fuel_cost': 0.0})
        u['days'].add(log.work_date)
        u['hours'] += float(log.run_hours or 0)
    for entry in fuel.select_related('asset'):
        u = usage.setdefault(entry.asset_id, {'asset': entry.asset, 'days': set(), 'hours': 0.0,
                                              'fuel_qty': 0.0, 'fuel_cost': 0.0})
        u['fuel_qty'] += float(entry.quantity or 0)
        u['fuel_cost'] += float(entry.total_cost or 0)
    if not usage:
        return C.empty(cols, 'No asset work or fuel logs in this window.',
                       company_id=str(company_id), title='Asset Usage')

    # Where each asset is right now (an open assignment has no end date).
    open_assignments = {
        a.asset_id: a for a in AssetAssignment.objects.filter(
            asset_id__in=usage.keys(), assigned_to__isnull=True).select_related('project')
    }
    rows = []
    for asset_id, u in sorted(usage.items(), key=lambda kv: -kv[1]['hours']):
        asset, days, hours = u['asset'], len(u['days']), u['hours']
        assignment = open_assignments.get(asset_id)
        rows.append({
            'asset_code': asset.asset_code, 'asset': asset.name,
            'status': asset.status, 'days_worked': days or None,
            'run_hours': str(round(hours, 3)),
            'avg_hours_per_day': str(round(hours / days, 2)) if days else None,
            'fuel_qty': str(round(u['fuel_qty'], 3)),
            'fuel_cost': str(round(u['fuel_cost'], 3)),
            # Consumption only means something once the asset has logged run hours.
            'litres_per_hour': str(round(u['fuel_qty'] / hours, 3)) if hours else None,
            'deployed_to': (assignment.project.project_code
                            if assignment and assignment.project else None),
        })
    tot_hours = sum(float(r['run_hours']) for r in rows)
    tot_fuel = sum(float(r['fuel_qty']) for r in rows)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'assets': len(rows),
            'assets_idle': sum(1 for r in rows if not r['days_worked']),
            'run_hours': str(round(tot_hours, 3)),
            'fuel_qty': str(round(tot_fuel, 3)),
            'fuel_cost': str(round(sum(float(r['fuel_cost']) for r in rows), 3)),
            'litres_per_hour': str(round(tot_fuel / tot_hours, 3)) if tot_hours else None,
            'busiest_asset': rows[0]['asset'],
        },
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref, 'title': 'Asset Usage'},
    }
