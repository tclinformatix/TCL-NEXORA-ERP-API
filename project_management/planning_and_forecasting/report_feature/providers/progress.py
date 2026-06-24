"""
Phase 9 · Part 4 — Progress category providers.

Execution-progress reports from ``ScheduleTask`` progress, ``Milestone`` status,
the Phase-4 ``BurnSeries`` (S-curve), and the project ``DashboardKPISnapshot`` RAG.
"""

from ...models import Milestone, BurnSeries
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_PROJECT = {'type': 'string', 'required': True, 'label': 'Project code'}


@register('project_status_rag', 'Project Status Report (RAG)', 'progress',
          description="Composite + per-domain RAG status from the latest dashboard snapshot.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='pf-dashboard.view')
def project_status_rag(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('project', scope_ref, user_companies)
    cols = [{'key': 'domain', 'label': 'Domain', 'type': 'string'},
            {'key': 'rag', 'label': 'RAG', 'type': 'string'}]
    if not snap:
        return C.empty(cols, 'No project snapshot — refresh first.', scope_ref=scope_ref)
    rows = [{'domain': d, 'rag': r} for d, r in (snap.health_breakdown or {}).items()]
    return {'columns': cols, 'rows': rows,
            'summary': {'composite_health': snap.health, 'as_of_date': C.isodate(snap.as_of_date)},
            'meta': {'scope_ref': scope_ref, 'title': 'Project Status (RAG)'}}


@register('task_completion', 'Task Completion Report', 'progress',
          description="Per-task progress % and status, with a status breakdown.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-wbs.view')
def task_completion(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    tasks = schedule.tasks.order_by('sort_order', 'wbs_code')
    rows, by_status, total_pct, n = [], {}, 0.0, 0
    for t in tasks:
        rows.append({'wbs_code': t.wbs_code, 'title': t.task_name,
                     'progress_pct': C.dec(t.progress_percentage), 'status': t.status})
        by_status[t.status] = by_status.get(t.status, 0) + 1
        if t.progress_percentage is not None:
            total_pct += float(t.progress_percentage)
            n += 1
    avg = round(total_pct / n, 2) if n else None
    return {
        'columns': [
            {'key': 'wbs_code', 'label': 'WBS', 'type': 'string'},
            {'key': 'title', 'label': 'Task', 'type': 'string'},
            {'key': 'progress_pct', 'label': 'Progress %', 'type': 'number'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
        ],
        'rows': rows,
        'summary': {'task_count': len(rows), 'by_status': by_status, 'avg_progress_pct': avg},
        'meta': {'scope_ref': scope_ref, 'title': 'Task Completion'},
    }


@register('milestone_completion', 'Milestone Completion Report', 'progress',
          description="Milestone hit/missed/upcoming counts with the detail list.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-wbs.view')
def milestone_completion(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    milestones = Milestone.objects.filter(schedule=schedule).order_by('target_date')
    rows = [{'name': m.name, 'status': m.status,
             'target_date': C.isodate(m.target_date), 'actual_date': C.isodate(m.actual_date)}
            for m in milestones]
    achieved = sum(1 for m in milestones if m.status == 'achieved')
    missed = sum(1 for m in milestones if m.status == 'missed')
    total = len(rows)
    hit_rate = round((achieved / total) * 100, 2) if total else None
    return {
        'columns': [
            {'key': 'name', 'label': 'Milestone', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'target_date', 'label': 'Target', 'type': 'date'},
            {'key': 'actual_date', 'label': 'Actual', 'type': 'date'},
        ],
        'rows': rows,
        'summary': {'total': total, 'achieved': achieved, 'missed': missed, 'hit_rate_pct': hit_rate},
        'meta': {'scope_ref': scope_ref, 'title': 'Milestone Completion'},
    }


@register('s_curve', 'S Curve', 'progress',
          description="Planned vs actual cumulative value over time (Phase-4 BurnSeries).",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def s_curve(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    points = (BurnSeries.objects.filter(schedule=schedule, series_type='s_curve')
              .order_by('as_of_date'))
    cols = [
        {'key': 'as_of_date', 'label': 'Date', 'type': 'date'},
        {'key': 'planned_value', 'label': 'Planned', 'type': 'number'},
        {'key': 'actual_value', 'label': 'Actual', 'type': 'number'},
        {'key': 'scope_total', 'label': 'Scope Total', 'type': 'number'},
    ]
    if not points:
        return C.empty(cols, 'No S-curve series yet — generate the burn series first.',
                       scope_ref=scope_ref, title='S Curve')
    rows = [{'as_of_date': C.isodate(p.as_of_date), 'planned_value': C.dec(p.planned_value),
             'actual_value': C.dec(p.actual_value), 'scope_total': C.dec(p.scope_total)}
            for p in points]
    return {'columns': cols, 'rows': rows,
            'summary': {'points': len(rows)},
            'meta': {'scope_ref': scope_ref, 'title': 'S Curve'}}


@register('progress_report', 'Progress Report', 'progress',
          description="Overall + per-task progress snapshot (daily/weekly/monthly share this provider).",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'period': {'type': 'string', 'required': False,
                                    'choices': ['daily', 'weekly', 'monthly'], 'label': 'Period'}},
          required_permission='planning-wbs.view')
def progress_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    tasks = list(schedule.tasks.all())
    # Weighted overall progress (fall back to simple mean when no weights).
    weighted_num = weighted_den = simple_sum = n = 0.0
    rows = []
    for t in tasks:
        pct = float(t.progress_percentage or 0)
        w = float(t.weight) if t.weight is not None else None
        if w is not None:
            weighted_num += pct * w
            weighted_den += w
        simple_sum += pct
        n += 1
        rows.append({'wbs_code': t.wbs_code, 'title': t.task_name,
                     'progress_pct': C.dec(t.progress_percentage), 'status': t.status})
    overall = (round(weighted_num / weighted_den, 2) if weighted_den
               else (round(simple_sum / n, 2) if n else None))
    return {
        'columns': [
            {'key': 'wbs_code', 'label': 'WBS', 'type': 'string'},
            {'key': 'title', 'label': 'Task', 'type': 'string'},
            {'key': 'progress_pct', 'label': 'Progress %', 'type': 'number'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
        ],
        'rows': rows,
        'summary': {'period': params.get('period', 'weekly'), 'overall_progress_pct': overall,
                    'task_count': len(rows)},
        'meta': {'scope_ref': scope_ref, 'title': 'Progress Report'},
    }
