"""
Phase 9 · Part 4 — Planning category providers.

Structural schedule reports read straight from the WBS/scheduling facts
(``ScheduleTask``, ``TaskDependency``, ``Milestone``) and the Phase-4 CPM facts
(``ScheduleAnalysis`` / ``TaskScheduleResult``). No KPI recomputation.
"""

from datetime import date, datetime, timedelta

from ...models import TaskDependency, Milestone, TaskScheduleResult, Calendar
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_PROJECT = {'type': 'string', 'required': True, 'label': 'Project code'}


def _parse_date(value):
    """Params arrive as ISO strings from the API and as dates from a schedule run."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


@register('wbs_report', 'Work Breakdown Structure Report', 'planning',
          description="The full WBS task tree: code, type, dates, duration, progress, weight.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-wbs.view')
def wbs_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    tasks = schedule.tasks.order_by('sort_order', 'wbs_code')
    rows = [{
        'wbs_code': t.wbs_code, 'title': t.task_name, 'task_type': t.task_type,
        'planned_start': C.isodate(t.planned_start), 'planned_end': C.isodate(t.planned_end),
        'duration_days': t.planned_duration_days,
        'progress_pct': C.dec(t.progress_percentage), 'status': t.status,
        'weight': C.dec(t.weight), 'is_critical': t.is_critical_path,
    } for t in tasks]
    return {
        'columns': [
            {'key': 'wbs_code', 'label': 'WBS', 'type': 'string'},
            {'key': 'title', 'label': 'Task', 'type': 'string'},
            {'key': 'task_type', 'label': 'Type', 'type': 'string'},
            {'key': 'planned_start', 'label': 'Start', 'type': 'date'},
            {'key': 'planned_end', 'label': 'Finish', 'type': 'date'},
            {'key': 'duration_days', 'label': 'Duration (d)', 'type': 'number'},
            {'key': 'progress_pct', 'label': 'Progress %', 'type': 'number'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'weight', 'label': 'Weight', 'type': 'number'},
            {'key': 'is_critical', 'label': 'Critical', 'type': 'boolean'},
        ],
        'rows': rows,
        'summary': {'task_count': len(rows)},
        'meta': {'scope_ref': scope_ref, 'schedule_id': str(schedule.id),
                 'title': 'Work Breakdown Structure'},
    }


@register('dependency_report', 'Dependency Report', 'planning',
          description="All task dependencies (type + lag) in a schedule.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-wbs.view')
def dependency_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    deps = (TaskDependency.objects
            .filter(predecessor__schedule=schedule, successor__schedule=schedule)
            .select_related('predecessor', 'successor'))
    rows = [{
        'predecessor': d.predecessor.wbs_code or d.predecessor.task_name,
        'successor': d.successor.wbs_code or d.successor.task_name,
        'type': d.dependency_type, 'lag_days': d.lag_days,
    } for d in deps]
    return {
        'columns': [
            {'key': 'predecessor', 'label': 'Predecessor', 'type': 'string'},
            {'key': 'successor', 'label': 'Successor', 'type': 'string'},
            {'key': 'type', 'label': 'Type', 'type': 'string'},
            {'key': 'lag_days', 'label': 'Lag (d)', 'type': 'number'},
        ],
        'rows': rows,
        'summary': {'dependency_count': len(rows)},
        'meta': {'scope_ref': scope_ref, 'title': 'Dependency Report'},
    }


@register('milestone_tracking', 'Milestone Tracking Report', 'planning',
          description="Milestones with target/actual dates, status and slip days.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-wbs.view')
def milestone_tracking(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    milestones = Milestone.objects.filter(schedule=schedule).order_by('target_date')
    rows = []
    for m in milestones:
        slip = None
        if m.actual_date and m.target_date:
            slip = (m.actual_date - m.target_date).days
        rows.append({
            'name': m.name, 'type': m.milestone_type, 'status': m.status,
            'target_date': C.isodate(m.target_date), 'actual_date': C.isodate(m.actual_date),
            'slip_days': slip, 'contractual': m.is_contractual,
        })
    by_status = {}
    for r in rows:
        by_status[r['status']] = by_status.get(r['status'], 0) + 1
    return {
        'columns': [
            {'key': 'name', 'label': 'Milestone', 'type': 'string'},
            {'key': 'type', 'label': 'Type', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'target_date', 'label': 'Target', 'type': 'date'},
            {'key': 'actual_date', 'label': 'Actual', 'type': 'date'},
            {'key': 'slip_days', 'label': 'Slip (d)', 'type': 'number'},
            {'key': 'contractual', 'label': 'Contractual', 'type': 'boolean'},
        ],
        'rows': rows,
        'summary': {'total': len(rows), 'by_status': by_status},
        'meta': {'scope_ref': scope_ref, 'title': 'Milestone Tracking'},
    }


@register('critical_path_report', 'Critical Path Report', 'planning',
          description="Critical activities from the latest CPM analysis (float ≤ 0).",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def critical_path_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [
        {'key': 'wbs_code', 'label': 'WBS', 'type': 'string'},
        {'key': 'title', 'label': 'Task', 'type': 'string'},
        {'key': 'early_start', 'label': 'ES', 'type': 'date'},
        {'key': 'early_finish', 'label': 'EF', 'type': 'date'},
        {'key': 'total_float', 'label': 'Total Float (d)', 'type': 'number'},
    ]
    analysis = C.latest_analysis(schedule)
    if not analysis:
        return C.empty(cols, 'No CPM analysis yet — run recalculate first.',
                       scope_ref=scope_ref, title='Critical Path')
    results = (TaskScheduleResult.objects.filter(analysis=analysis, is_critical=True)
               .select_related('task').order_by('early_start'))
    rows = [{
        'wbs_code': r.task.wbs_code, 'title': r.task.task_name,
        'early_start': C.isodate(r.early_start), 'early_finish': C.isodate(r.early_finish),
        'total_float': r.total_float_days,
    } for r in results]
    return {
        'columns': cols, 'rows': rows,
        'summary': {'critical_count': len(rows),
                    'critical_path_length_days': analysis.critical_path_length_days,
                    'project_finish_date': C.isodate(analysis.project_finish_date),
                    'as_of_date': C.isodate(analysis.as_of_date)},
        'meta': {'scope_ref': scope_ref, 'title': 'Critical Path'},
    }


@register('schedule_analysis_report', 'Schedule Analysis Report', 'planning',
          description="Latest CPM analysis header: finish date, CP length, min float, SPI, progress.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def schedule_analysis_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    analysis = C.latest_analysis(schedule)
    if not analysis:
        return C.empty(cols, 'No CPM analysis yet — run recalculate first.',
                       scope_ref=scope_ref, title='Schedule Analysis')
    rows = [
        {'metric': 'project_finish_date', 'value': C.isodate(analysis.project_finish_date)},
        {'metric': 'critical_path_length_days', 'value': analysis.critical_path_length_days},
        {'metric': 'total_float_min', 'value': analysis.total_float_min},
        {'metric': 'spi', 'value': C.dec(analysis.spi)},
        {'metric': 'overall_progress', 'value': C.dec(analysis.overall_progress)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'as_of_date': C.isodate(analysis.as_of_date)},
            'meta': {'scope_ref': scope_ref, 'title': 'Schedule Analysis'}}


@register('baseline_comparison', 'Baseline Comparison Report', 'planning',
          description="Per-task baseline vs planned dates with start/finish variance.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='planning-schedule.view')
def baseline_comparison(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    tasks = schedule.tasks.exclude(baseline_start__isnull=True).order_by('sort_order', 'wbs_code')
    rows = []
    for t in tasks:
        start_var = (t.planned_start - t.baseline_start).days if t.planned_start and t.baseline_start else None
        finish_var = (t.planned_end - t.baseline_end).days if t.planned_end and t.baseline_end else None
        rows.append({
            'wbs_code': t.wbs_code, 'title': t.task_name,
            'baseline_start': C.isodate(t.baseline_start), 'planned_start': C.isodate(t.planned_start),
            'baseline_end': C.isodate(t.baseline_end), 'planned_end': C.isodate(t.planned_end),
            'start_var_days': start_var, 'finish_var_days': finish_var,
        })
    return {
        'columns': [
            {'key': 'wbs_code', 'label': 'WBS', 'type': 'string'},
            {'key': 'title', 'label': 'Task', 'type': 'string'},
            {'key': 'baseline_start', 'label': 'Baseline Start', 'type': 'date'},
            {'key': 'planned_start', 'label': 'Planned Start', 'type': 'date'},
            {'key': 'baseline_end', 'label': 'Baseline End', 'type': 'date'},
            {'key': 'planned_end', 'label': 'Planned End', 'type': 'date'},
            {'key': 'start_var_days', 'label': 'Start Var (d)', 'type': 'number'},
            {'key': 'finish_var_days', 'label': 'Finish Var (d)', 'type': 'number'},
        ],
        'rows': rows,
        'summary': {'task_count': len(rows)},
        'meta': {'scope_ref': scope_ref, 'title': 'Baseline Comparison'},
    }


@register('calendar_utilisation_report', 'Calendar Utilisation Report', 'planning',
          description="Each working calendar's weekly pattern, holidays and effective working "
                      "days over a window, plus what is scheduled against it.",
          params_schema={'company_id': _COMPANY,
                         'date_from': {'type': 'date', 'required': False, 'label': 'From'},
                         'date_to': {'type': 'date', 'required': False, 'label': 'To'}},
          required_permission='planning-schedule.view')
def calendar_utilisation_report(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    cols = [
        {'key': 'calendar', 'label': 'Calendar', 'type': 'string'},
        {'key': 'calendar_type', 'label': 'Type', 'type': 'string'},
        {'key': 'is_default', 'label': 'Default', 'type': 'string'},
        {'key': 'working_days_per_week', 'label': 'Working Days / Week', 'type': 'number'},
        {'key': 'hours_per_week', 'label': 'Hours / Week', 'type': 'number'},
        {'key': 'calendar_days', 'label': 'Calendar Days', 'type': 'number'},
        {'key': 'working_days', 'label': 'Working Days', 'type': 'number'},
        {'key': 'holidays', 'label': 'Holidays Lost', 'type': 'number'},
        {'key': 'working_hours', 'label': 'Working Hours', 'type': 'number'},
        {'key': 'schedules', 'label': 'Schedules', 'type': 'number'},
        {'key': 'tasks', 'label': 'Tasks', 'type': 'number'},
    ]
    calendars = (Calendar.objects.filter(company_id=company_id)
                 .prefetch_related('workdays', 'holidays').order_by('name'))
    if not calendars:
        return C.empty(cols, 'No calendars defined for this company.',
                       company_id=str(company_id), title='Calendar Utilisation')

    # Default window: the next 90 days, so "utilisation" means the period being planned.
    start = _parse_date(params.get('date_from')) or date.today()
    end = _parse_date(params.get('date_to')) or (start + timedelta(days=90))
    if end < start:
        start, end = end, start
    span = [start + timedelta(days=i) for i in range((end - start).days + 1)]

    rows = []
    for cal in calendars:
        pattern = {w.weekday: w for w in cal.workdays.all()}
        # A calendar with no workday rows has no pattern to measure — not a zero week.
        week_days = sum(1 for w in pattern.values() if w.is_working) if pattern else None
        week_hours = (sum(float(w.working_hours or 0) for w in pattern.values() if w.is_working)
                      if pattern else None)
        # A recurring holiday matches on month/day in every year the window spans.
        overrides, off_days = set(), set()
        for h in cal.holidays.all():
            if h.recurring:
                hits = [d for d in span if (d.month, d.day) == (h.date.month, h.date.day)]
            else:
                hits = [h.date] if start <= h.date <= end else []
            (overrides if h.is_working_override else off_days).update(hits)
        working_days = holidays_lost = 0
        working_hours = 0.0
        if pattern:
            for d in span:
                wd = pattern.get(d.weekday())
                scheduled = bool(wd and wd.is_working)
                if scheduled and d in off_days:
                    holidays_lost += 1
                    continue
                if scheduled or d in overrides:
                    working_days += 1
                    working_hours += float((wd.working_hours if wd else 0) or 0)
        rows.append({
            'calendar': cal.name, 'calendar_type': cal.get_calendar_type_display(),
            'is_default': 'Yes' if cal.is_default else 'No',
            'working_days_per_week': week_days,
            'hours_per_week': str(round(week_hours, 2)) if week_hours is not None else None,
            'calendar_days': len(span),
            'working_days': working_days if pattern else None,
            'holidays': holidays_lost if pattern else None,
            'working_hours': str(round(working_hours, 2)) if pattern else None,
            'schedules': cal.schedules.count(),
            'tasks': cal.tasks.count(),
        })
    unpatterned = [r['calendar'] for r in rows if r['working_days'] is None]
    used = [r for r in rows if r['schedules'] or r['tasks']]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'calendars': len(rows), 'window_from': start.isoformat(), 'window_to': end.isoformat(),
            'calendar_days': len(span),
            'default_calendar': next((r['calendar'] for r in rows if r['is_default'] == 'Yes'), None),
            'calendars_in_use': len(used),
            'calendars_unused': len(rows) - len(used),
            'calendars_without_workdays': len(unpatterned),
        },
        'meta': {'company_id': str(company_id), 'title': 'Calendar Utilisation',
                 'unpatterned_calendars': unpatterned},
    }
