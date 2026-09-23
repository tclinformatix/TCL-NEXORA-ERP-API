"""
Phase 9 · Part 6 — Executive-KPI category providers.

KPI dashboards flatten the canonical ``DashboardKPISnapshot`` bundle for a scope —
the very same materialised read model the Phase-8 cockpit serves, so executive KPIs
and the dashboard are identical by construction.
"""

from datetime import date

from django.apps import apps
from django.db.models import F

from project_management.models import Project

from ...models import (Resource, ResourceAssignment, Team, BudgetLine, DailyProgressReport)
from ..report_registry import register
from . import _common as C


def _company_scoped(model, company_id):
    """Filter a commitment model to a company, whichever way it reaches one."""
    names = {f.name for f in model._meta.get_fields()}
    if 'company' in names:
        return model.objects.filter(company_id=company_id)
    if 'quality_plan' in names:
        return model.objects.filter(quality_plan__company_id=company_id)
    if 'risk' in names:
        return model.objects.filter(risk__company_id=company_id)
    if 'meeting' in names:
        return model.objects.filter(meeting__company_id=company_id)
    if 'project' in names:
        return model.objects.filter(project__project_type__company__id=company_id)
    return None

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}


def _flatten_bundle(snap):
    rows = []
    for section, metrics in (snap.kpis or {}).items():
        if not isinstance(metrics, dict):
            continue
        for metric, value in metrics.items():
            if isinstance(value, (list, dict)):
                continue
            rows.append({'section': section, 'metric': metric, 'value': value})
    return rows


_BUNDLE_COLS = [
    {'key': 'section', 'label': 'Section', 'type': 'string'},
    {'key': 'metric', 'label': 'Metric', 'type': 'string'},
    {'key': 'value', 'label': 'Value', 'type': 'string'},
]


@register('portfolio_kpi_dashboard', 'Portfolio KPI Dashboard', 'kpi',
          description="All KPI bundle metrics for a portfolio (single source of truth).",
          params_schema={'company_id': _COMPANY, 'scope_ref': {'type': 'string', 'required': True,
                                                               'label': 'Portfolio id'}},
          required_permission='pf-dashboard.view')
def portfolio_kpi_dashboard(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('portfolio', scope_ref, user_companies)
    if not snap:
        return C.empty(_BUNDLE_COLS, 'No portfolio snapshot — refresh first.',
                       scope_level='portfolio', scope_ref=scope_ref)
    return {'columns': _BUNDLE_COLS, 'rows': _flatten_bundle(snap),
            'summary': {'health': snap.health, 'as_of_date': C.isodate(snap.as_of_date)},
            'meta': {'scope_level': 'portfolio', 'scope_ref': scope_ref,
                     'title': 'Portfolio KPI Dashboard'}}


@register('project_kpi_dashboard', 'Project KPI Dashboard', 'kpi',
          description="All KPI bundle metrics for a project (single source of truth).",
          params_schema={'company_id': _COMPANY, 'scope_ref': {'type': 'string', 'required': True,
                                                               'label': 'Project code'}},
          required_permission='pf-dashboard.view')
def project_kpi_dashboard(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('project', scope_ref, user_companies)
    if not snap:
        return C.empty(_BUNDLE_COLS, 'No project snapshot — refresh first.',
                       scope_level='project', scope_ref=scope_ref)
    return {'columns': _BUNDLE_COLS, 'rows': _flatten_bundle(snap),
            'summary': {'health': snap.health, 'as_of_date': C.isodate(snap.as_of_date)},
            'meta': {'scope_level': 'project', 'scope_ref': scope_ref,
                     'title': 'Project KPI Dashboard'}}


# ---------------------------------------------------------------------------
# Scopes the cockpit does not snapshot
#
# ``DashboardKPISnapshot`` is only ever written for portfolio / program / project,
# so the two dashboards above can read it. Department, team and individual have no
# snapshot to read — reading one would render an empty page forever — so these
# compute live off the same Phase-2 facts (``ResourceUtilisationFact``,
# ``ResourceAssignment``, ``ScheduleTask``) the resource reports use, and say so in
# ``meta.basis``. The SLA / productivity / efficiency views are cross-cutting: they
# read whichever fact already owns that number rather than deriving a new one.
# ---------------------------------------------------------------------------

_LIVE = 'Computed live — this scope has no dashboard snapshot.'


def _pct(part, whole, places=2):
    return str(round(part / whole * 100, places)) if whole else None


def _latest_facts(company_id):
    """Latest ResourceUtilisationFact per resource → {resource_id: fact}."""
    out = {}
    for resource in Resource.objects.filter(company_id=company_id):
        fact = resource.utilisation_facts.order_by('-period_date').first()
        if fact:
            out[resource.pk] = fact
    return out


def _assignment_kpis(resource_ids):
    """Assignment + task counts for a set of resources (one query each)."""
    assignments = (ResourceAssignment.objects.filter(resource_id__in=resource_ids)
                   .select_related('task'))
    today = date.today()
    total = done = overdue = 0
    planned_hours = actual_hours = 0.0
    tasks = set()
    for a in assignments:
        total += 1
        planned_hours += float(a.planned_hours or 0)
        actual_hours += float(a.actual_hours or 0)
        task = a.task
        tasks.add(task.pk)
        if task.status == 'completed':
            done += 1
        elif task.status != 'cancelled' and task.planned_end and task.planned_end < today:
            overdue += 1
    return {'assignments': total, 'tasks': len(tasks), 'completed': done, 'overdue': overdue,
            'planned_hours': planned_hours, 'actual_hours': actual_hours}


@register('department_kpi_dashboard', 'Department KPI Dashboard', 'kpi',
          description="Headcount, utilisation and delivery per HRM department, computed from "
                      "the resources tagged to it.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def department_kpi_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    facts = _latest_facts(company_id)
    cols = [
        {'key': 'department_ref', 'label': 'Department', 'type': 'string'},
        {'key': 'resources', 'label': 'Resources', 'type': 'number'},
        {'key': 'teams', 'label': 'Teams', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'assignments', 'label': 'Assignments', 'type': 'number'},
        {'key': 'tasks_completed', 'label': 'Tasks Done', 'type': 'number'},
        {'key': 'tasks_overdue', 'label': 'Tasks Overdue', 'type': 'number'},
        {'key': 'on_time_pct', 'label': 'On Time %', 'type': 'number'},
        {'key': 'planned_budget', 'label': 'Planned Budget', 'type': 'number'},
    ]
    groups = {}
    for resource in Resource.objects.filter(company_id=company_id, status='active'):
        groups.setdefault(resource.department_ref or '(no department)', []).append(resource)
    if not groups:
        return C.empty(cols, 'No active resources in this company.',
                       company_id=str(company_id), title='Department KPI Dashboard')
    team_counts = {}
    for team in Team.objects.filter(company_id=company_id, is_active=True):
        key = team.department_ref or '(no department)'
        team_counts[key] = team_counts.get(key, 0) + 1
    budget_by_dept = {}
    for line in BudgetLine.objects.filter(version__budget__company_id=company_id,
                                          department_ref__isnull=False):
        budget_by_dept[line.department_ref] = (budget_by_dept.get(line.department_ref, 0.0)
                                               + float(line.planned_amount_base or 0))

    rows = []
    for dept, resources in sorted(groups.items()):
        ids = [r.pk for r in resources]
        k = _assignment_kpis(ids)
        mine = [facts[i] for i in ids if i in facts]
        available = sum(float(f.available_hours or 0) for f in mine)
        allocated = sum(float(f.allocated_hours or 0) for f in mine)
        closed = k['completed'] + k['overdue']
        rows.append({
            'department_ref': dept, 'resources': len(resources),
            'teams': team_counts.get(dept, 0),
            'utilisation_pct': _pct(allocated, available),
            'assignments': k['assignments'], 'tasks_completed': k['completed'],
            'tasks_overdue': k['overdue'],
            # Measured only across work that has actually come due.
            'on_time_pct': _pct(k['completed'], closed),
            'planned_budget': str(round(budget_by_dept.get(dept, 0.0), 3)),
        })
    return {
        'columns': cols, 'rows': rows,
        'summary': {'departments': len(rows),
                    'resources': sum(r['resources'] for r in rows),
                    'assignments': sum(r['assignments'] for r in rows),
                    'tasks_overdue': sum(r['tasks_overdue'] for r in rows)},
        'meta': {'company_id': str(company_id), 'title': 'Department KPI Dashboard',
                 'basis': _LIVE},
    }


@register('team_kpi_dashboard', 'Team KPI Dashboard', 'kpi',
          description="Utilisation and delivery per team, from its members' utilisation facts "
                      "and the tasks they are assigned to.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def team_kpi_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    facts = _latest_facts(company_id)
    cols = [
        {'key': 'team', 'label': 'Team', 'type': 'string'},
        {'key': 'lead', 'label': 'Lead', 'type': 'string'},
        {'key': 'members', 'label': 'Members', 'type': 'number'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'assignments', 'label': 'Assignments', 'type': 'number'},
        {'key': 'tasks', 'label': 'Tasks', 'type': 'number'},
        {'key': 'tasks_completed', 'label': 'Done', 'type': 'number'},
        {'key': 'tasks_overdue', 'label': 'Overdue', 'type': 'number'},
        {'key': 'on_time_pct', 'label': 'On Time %', 'type': 'number'},
        {'key': 'hours_efficiency_pct', 'label': 'Actual vs Planned h %', 'type': 'number'},
    ]
    teams = (Team.objects.filter(company_id=company_id, is_active=True)
             .select_related('lead').prefetch_related('members').order_by('name'))
    rows = []
    for team in teams:
        ids = [m.resource_id for m in team.members.all()]
        k = _assignment_kpis(ids) if ids else {
            'assignments': 0, 'tasks': 0, 'completed': 0, 'overdue': 0,
            'planned_hours': 0.0, 'actual_hours': 0.0}
        mine = [facts[i] for i in ids if i in facts]
        available = sum(float(f.available_hours or 0) for f in mine)
        allocated = sum(float(f.allocated_hours or 0) for f in mine)
        closed = k['completed'] + k['overdue']
        rows.append({
            'team': team.name,
            'lead': getattr(team.lead, 'employee_name', None) or (str(team.lead) if team.lead else None),
            'members': len(ids), 'utilisation_pct': _pct(allocated, available),
            'assignments': k['assignments'], 'tasks': k['tasks'],
            'tasks_completed': k['completed'], 'tasks_overdue': k['overdue'],
            'on_time_pct': _pct(k['completed'], closed),
            'hours_efficiency_pct': _pct(k['actual_hours'], k['planned_hours']),
        })
    if not rows:
        return C.empty(cols, 'No active teams in this company.',
                       company_id=str(company_id), title='Team KPI Dashboard')
    return {
        'columns': cols, 'rows': rows,
        'summary': {'teams': len(rows), 'members': sum(r['members'] for r in rows),
                    'assignments': sum(r['assignments'] for r in rows),
                    'tasks_overdue': sum(r['tasks_overdue'] for r in rows),
                    'teams_without_members': sum(1 for r in rows if not r['members'])},
        'meta': {'company_id': str(company_id), 'title': 'Team KPI Dashboard', 'basis': _LIVE},
    }


@register('individual_kpi_dashboard', 'Individual KPI Dashboard', 'kpi',
          description="Per-person utilisation, workload and on-time delivery for personnel resources.",
          params_schema={'company_id': _COMPANY},
          required_permission='resource-planning.view')
def individual_kpi_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    facts = _latest_facts(company_id)
    cols = [
        {'key': 'resource', 'label': 'Person', 'type': 'string'},
        {'key': 'code', 'label': 'Code', 'type': 'string'},
        {'key': 'department_ref', 'label': 'Department', 'type': 'string'},
        {'key': 'utilisation_pct', 'label': 'Utilisation %', 'type': 'number'},
        {'key': 'billable_hours', 'label': 'Billable (h)', 'type': 'number'},
        {'key': 'bench_hours', 'label': 'Bench (h)', 'type': 'number'},
        {'key': 'assignments', 'label': 'Assignments', 'type': 'number'},
        {'key': 'tasks_completed', 'label': 'Done', 'type': 'number'},
        {'key': 'tasks_overdue', 'label': 'Overdue', 'type': 'number'},
        {'key': 'on_time_pct', 'label': 'On Time %', 'type': 'number'},
    ]
    people = (Resource.objects.filter(company_id=company_id, resource_type='personnel',
                                      status='active').order_by('name'))
    rows = []
    for person in people:
        fact = facts.get(person.pk)
        k = _assignment_kpis([person.pk])
        closed = k['completed'] + k['overdue']
        rows.append({
            'resource': person.name, 'code': person.code,
            'department_ref': person.department_ref,
            # No fact means nobody has computed utilisation for this person yet.
            'utilisation_pct': C.dec(fact.utilisation_pct) if fact else None,
            'billable_hours': C.dec(fact.billable_hours) if fact else None,
            'bench_hours': C.dec(fact.bench_hours) if fact else None,
            'assignments': k['assignments'], 'tasks_completed': k['completed'],
            'tasks_overdue': k['overdue'], 'on_time_pct': _pct(k['completed'], closed),
        })
    if not rows:
        return C.empty(cols, 'No active personnel resources in this company.',
                       company_id=str(company_id), title='Individual KPI Dashboard')
    measured = [r for r in rows if r['utilisation_pct'] is not None]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'people': len(rows), 'people_measured': len(measured),
            'unassigned': sum(1 for r in rows if not r['assignments']),
            'with_overdue': sum(1 for r in rows if r['tasks_overdue']),
            'avg_utilisation_pct': (str(round(sum(float(r['utilisation_pct']) for r in measured)
                                              / len(measured), 2)) if measured else None),
        },
        'meta': {'company_id': str(company_id), 'title': 'Individual KPI Dashboard',
                 'basis': _LIVE},
    }


# Every commitment in P&F that carries both a due date and a closed state.
# (model, label, due field, closed statuses, completion-date field or None)
_SLA_SOURCES = [
    ('Issue', 'Issues', 'due_date', ('resolved', 'closed'), 'resolved_date'),
    ('Defect', 'Defects', 'due_date', ('closed', 'verified'), 'resolved_date'),
    ('CorrectivePreventiveAction', 'CAPAs', 'due_date', ('closed',), None),
    ('RiskResponse', 'Risk Responses', 'due_date', ('completed',), None),
    ('MeetingActionItem', 'Meeting Actions', 'due_date', ('completed', 'closed'), None),
    ('DocumentReview', 'Document Reviews', 'due_date', ('approved', 'closed'), None),
    ('Deliverable', 'Deliverables', 'due_date', ('accepted', 'completed'), None),
]


@register('sla_dashboard', 'SLA Dashboard', 'kpi',
          description="Due-date adherence across every commitment type that carries one — "
                      "open and overdue now, and closed on time versus late.",
          params_schema={'company_id': _COMPANY},
          required_permission='pf-dashboard.view')
def sla_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    today = date.today()
    cols = [
        {'key': 'commitment', 'label': 'Commitment', 'type': 'string'},
        {'key': 'total', 'label': 'Total', 'type': 'number'},
        {'key': 'with_due_date', 'label': 'With Due Date', 'type': 'number'},
        {'key': 'open', 'label': 'Open', 'type': 'number'},
        {'key': 'open_overdue', 'label': 'Open Overdue', 'type': 'number'},
        {'key': 'closed', 'label': 'Closed', 'type': 'number'},
        {'key': 'closed_on_time', 'label': 'Closed On Time', 'type': 'number'},
        {'key': 'closed_late', 'label': 'Closed Late', 'type': 'number'},
        {'key': 'on_time_pct', 'label': 'On Time %', 'type': 'number'},
        {'key': 'tracks_completion_date', 'label': 'Tracks Completion Date', 'type': 'string'},
    ]
    rows = []
    for model_name, label, due_field, closed_statuses, done_field in _SLA_SOURCES:
        model = apps.get_model('planning_and_forecasting', model_name)
        qs = _company_scoped(model, company_id)
        if qs is None:
            continue
        total = qs.count()
        if not total:
            continue
        dated = qs.filter(**{f'{due_field}__isnull': False})
        closed_qs = dated.filter(status__in=closed_statuses)
        open_qs = dated.exclude(status__in=closed_statuses)
        on_time = late = None
        if done_field:
            # Only these carry the date they were actually finished, so only these
            # can say whether the deadline was met — the rest report the open position.
            finished = closed_qs.filter(**{f'{done_field}__isnull': False})
            on_time = finished.filter(**{f'{done_field}__lte': F(due_field)}).count()
            late = finished.filter(**{f'{done_field}__gt': F(due_field)}).count()
        rows.append({
            'commitment': label, 'total': total, 'with_due_date': dated.count(),
            'tracks_completion_date': 'Yes' if done_field else 'No',
            'open': open_qs.count(),
            'open_overdue': open_qs.filter(**{f'{due_field}__lt': today}).count(),
            'closed': closed_qs.count(),
            'closed_on_time': on_time, 'closed_late': late,
            'on_time_pct': _pct(on_time, on_time + late) if on_time is not None else None,
        })
    if not rows:
        return C.empty(cols, 'No commitments with a due date recorded yet.',
                       company_id=str(company_id), title='SLA Dashboard')
    tracked = [r for r in rows if r['tracks_completion_date'] == 'Yes']
    on_time_total = sum(r['closed_on_time'] for r in tracked)
    closed_total = sum(r['closed_on_time'] + r['closed_late'] for r in tracked)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'commitment_types': len(rows),
            'with_due_date': sum(r['with_due_date'] for r in rows),
            'open_overdue': sum(r['open_overdue'] for r in rows),
            'on_time_pct': _pct(on_time_total, closed_total),
            'types_without_completion_date': len(rows) - len(tracked),
        },
        'meta': {'company_id': str(company_id), 'title': 'SLA Dashboard',
                 'as_of': today.isoformat(),
                 'basis': 'Adherence is measured only where the record stores the date it '
                          'was finished; elsewhere only the open position is reported.'},
    }


@register('productivity_dashboard', 'Productivity Dashboard', 'kpi',
          description="Output per labour hour and per head by month, from the site diary.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'date_from': {'type': 'date', 'required': False, 'label': 'From'},
                         'date_to': {'type': 'date', 'required': False, 'label': 'To'}},
          required_permission='construction-site.view')
def productivity_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = DailyProgressReport.objects.filter(company_id=company_id).prefetch_related('lines')
    scope_ref = params.get('scope_ref')
    if scope_ref:
        qs = qs.filter(project=C.resolve_project(scope_ref, user_companies))
    date_from, date_to = params.get('date_from'), params.get('date_to')
    if date_from:
        qs = qs.filter(report_date__gte=date_from)
    if date_to:
        qs = qs.filter(report_date__lte=date_to)
    cols = [
        {'key': 'period', 'label': 'Month', 'type': 'string'},
        {'key': 'days_logged', 'label': 'Days Logged', 'type': 'number'},
        {'key': 'headcount', 'label': 'Headcount (sum)', 'type': 'number'},
        {'key': 'labour_hours', 'label': 'Labour (h)', 'type': 'number'},
        {'key': 'quantity_done', 'label': 'Qty Done', 'type': 'number'},
        {'key': 'output_per_hour', 'label': 'Qty / Labour Hour', 'type': 'number'},
        {'key': 'output_per_head', 'label': 'Qty / Head', 'type': 'number'},
        {'key': 'weather_lost_hours', 'label': 'Weather Lost (h)', 'type': 'number'},
    ]
    agg = {}
    for dpr in qs.order_by('report_date'):
        a = agg.setdefault(dpr.report_date.strftime('%Y-%m'),
                           {'days': set(), 'head': 0, 'hours': 0.0, 'qty': 0.0, 'lost': 0.0})
        a['days'].add(dpr.report_date)
        a['lost'] += float(dpr.weather_lost_hours or 0)
        for ln in dpr.lines.all():
            if ln.line_type == 'labour':
                a['head'] += int(ln.headcount or 0)
                a['hours'] += float(ln.hours or 0)
            if ln.quantity_done is not None:
                a['qty'] += float(ln.quantity_done)
    if not agg:
        return C.empty(cols, 'No site diary entries in this window.',
                       company_id=str(company_id), title='Productivity Dashboard')
    rows = [{'period': k, 'days_logged': len(v['days']), 'headcount': v['head'],
             'labour_hours': str(round(v['hours'], 3)),
             'quantity_done': str(round(v['qty'], 3)),
             # Output with no labour behind it is unmeasured, not infinitely productive.
             'output_per_hour': str(round(v['qty'] / v['hours'], 4)) if v['hours'] else None,
             'output_per_head': str(round(v['qty'] / v['head'], 3)) if v['head'] else None,
             'weather_lost_hours': str(round(v['lost'], 3))}
            for k, v in sorted(agg.items())]
    tot_qty = sum(v['qty'] for v in agg.values())
    tot_hours = sum(v['hours'] for v in agg.values())
    rated = [r for r in rows if r['output_per_hour'] is not None]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'months': len(rows), 'days_logged': sum(r['days_logged'] for r in rows),
            'labour_hours': str(round(tot_hours, 3)),
            'quantity_done': str(round(tot_qty, 3)),
            'output_per_hour': str(round(tot_qty / tot_hours, 4)) if tot_hours else None,
            'weather_lost_hours': str(round(sum(v['lost'] for v in agg.values()), 3)),
            'best_month': (max(rated, key=lambda r: float(r['output_per_hour']))['period']
                           if rated else None),
        },
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref,
                 'title': 'Productivity Dashboard'},
    }


@register('efficiency_dashboard', 'Efficiency Dashboard', 'kpi',
          description="Cost and schedule efficiency per project (CPI/SPI from the latest EVM "
                      "snapshot) beside how much of each planned hour was actually spent.",
          params_schema={'company_id': _COMPANY},
          required_permission='schedule-forecast.view')
def efficiency_dashboard(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    cols = [
        {'key': 'project_code', 'label': 'Project', 'type': 'string'},
        {'key': 'project_name', 'label': 'Name', 'type': 'string'},
        {'key': 'as_of_date', 'label': 'EVM As Of', 'type': 'date'},
        {'key': 'cpi', 'label': 'CPI', 'type': 'number'},
        {'key': 'spi', 'label': 'SPI', 'type': 'number'},
        {'key': 'tcpi', 'label': 'TCPI', 'type': 'number'},
        {'key': 'planned_hours', 'label': 'Planned (h)', 'type': 'number'},
        {'key': 'actual_hours', 'label': 'Actual (h)', 'type': 'number'},
        {'key': 'hours_efficiency_pct', 'label': 'Actual vs Planned h %', 'type': 'number'},
    ]
    projects = list(Project.objects.filter(project_type__company__id=company_id)
                    .order_by('project_code'))
    if not projects:
        return C.empty(cols, 'No projects in this company.',
                       company_id=str(company_id), title='Efficiency Dashboard')
    rows = []
    for project in projects:
        schedule = C.primary_schedule(project)
        snap = (schedule.forecasts.order_by('-snapshot_date').first() if schedule else None)
        planned = actual = 0.0
        if schedule:
            for a in ResourceAssignment.objects.filter(task__schedule=schedule):
                planned += float(a.planned_hours or 0)
                actual += float(a.actual_hours or 0)
        rows.append({
            'project_code': project.project_code, 'project_name': project.project_name,
            # Null, not 1.00 — a project with no EVM snapshot is unmeasured, not perfect.
            'as_of_date': C.isodate(snap.snapshot_date) if snap else None,
            'cpi': C.dec(snap.cost_performance_index) if snap else None,
            'spi': C.dec(snap.schedule_performance_index) if snap else None,
            'tcpi': C.dec(snap.tcpi) if snap else None,
            'planned_hours': str(round(planned, 2)) if planned else None,
            'actual_hours': str(round(actual, 2)) if planned else None,
            'hours_efficiency_pct': _pct(actual, planned),
        })
    with_evm = [r for r in rows if r['cpi'] is not None or r['spi'] is not None]
    cpis = [float(r['cpi']) for r in rows if r['cpi'] is not None]
    spis = [float(r['spi']) for r in rows if r['spi'] is not None]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'projects': len(rows), 'projects_with_evm': len(with_evm),
            'projects_without_evm': len(rows) - len(with_evm),
            'avg_cpi': str(round(sum(cpis) / len(cpis), 4)) if cpis else None,
            'avg_spi': str(round(sum(spis) / len(spis), 4)) if spis else None,
            'under_performing_cost': sum(1 for v in cpis if v < 1),
            'under_performing_schedule': sum(1 for v in spis if v < 1),
        },
        'meta': {'company_id': str(company_id), 'title': 'Efficiency Dashboard'},
    }
