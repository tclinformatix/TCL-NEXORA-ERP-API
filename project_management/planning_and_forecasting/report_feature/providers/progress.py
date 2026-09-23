"""
Phase 9 · Part 4 — Progress category providers.

Execution-progress reports from ``ScheduleTask`` progress, ``Milestone`` status,
the Phase-4 ``BurnSeries`` (S-curve), the project ``DashboardKPISnapshot`` RAG, and the
Phase-11 site diary (``DailyProgressReport`` / ``DPRLine``) for what the site itself
recorded on the day.
"""

from datetime import timedelta

from ...models import Milestone, BurnSeries, DailyProgressReport, DPRLine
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


# ---------------------------------------------------------------------------
# Phase 11 site diary — DailyProgressReport / DPRLine
#
# The DPR is the only place the site's own record of a day lives: who was on it
# (``labour`` lines carry headcount + hours), what ran (``equipment`` hours), what
# got built (``work_done`` quantity), and what the weather took away. Everything
# below is a different slice of that same record — none of it re-derives progress
# from the schedule, which ``progress_report`` above already does.
# ---------------------------------------------------------------------------

_DATE_FROM = {'type': 'date', 'required': False, 'label': 'From'}
_DATE_TO = {'type': 'date', 'required': False, 'label': 'To'}


def _dpr_window(params, user_companies):
    """Resolve the project and its DPRs over the optional date window."""
    scope_ref = C.require(params, 'scope_ref')
    project = C.resolve_project(scope_ref, user_companies)
    qs = DailyProgressReport.objects.filter(project=project).prefetch_related('lines')
    date_from, date_to = params.get('date_from'), params.get('date_to')
    if date_from:
        qs = qs.filter(report_date__gte=date_from)
    if date_to:
        qs = qs.filter(report_date__lte=date_to)
    return scope_ref, project, qs.order_by('report_date')


def _line_totals(lines):
    """Fold DPR lines into the four numbers every periodic view of them reports."""
    out = {'headcount': 0, 'labour_hours': 0.0, 'equipment_hours': 0.0, 'quantity_done': 0.0}
    for ln in lines:
        if ln.line_type == 'labour':
            out['headcount'] += int(ln.headcount or 0)
            out['labour_hours'] += float(ln.hours or 0)
        elif ln.line_type == 'equipment':
            out['equipment_hours'] += float(ln.hours or 0)
        if ln.quantity_done is not None:
            out['quantity_done'] += float(ln.quantity_done)
    return out


def _n(value, places=2):
    return str(round(value, places))


@register('daily_progress_report', 'Daily Progress Report', 'progress',
          description="One day's site diary: labour, equipment, work done and the weather it lost.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'report_date': {'type': 'date', 'required': False, 'label': 'Date'}},
          required_permission='construction-site.view')
def daily_progress_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    project = C.resolve_project(scope_ref, user_companies)
    qs = DailyProgressReport.objects.filter(project=project).prefetch_related('lines')
    report_date = params.get('report_date')
    if report_date:
        qs = qs.filter(report_date=report_date)
    # No date given → the most recent day on record, not an arbitrary one.
    dpr = qs.order_by('-report_date', '-created_at').first()
    cols = [
        {'key': 'line_type', 'label': 'Type', 'type': 'string'},
        {'key': 'trade_resource_ref', 'label': 'Trade / Resource', 'type': 'string'},
        {'key': 'headcount', 'label': 'Headcount', 'type': 'number'},
        {'key': 'hours', 'label': 'Hours', 'type': 'number'},
        {'key': 'quantity_done', 'label': 'Qty Done', 'type': 'number'},
        {'key': 'remarks', 'label': 'Remarks', 'type': 'string'},
    ]
    if not dpr:
        msg = (f"No daily progress report for {report_date}." if report_date
               else "No daily progress reports logged for this project yet.")
        return C.empty(cols, msg, scope_ref=scope_ref, title='Daily Progress Report')
    lines = list(dpr.lines.all())
    rows = [{'line_type': ln.get_line_type_display(), 'trade_resource_ref': ln.trade_resource_ref,
             'headcount': ln.headcount, 'hours': C.dec(ln.hours),
             'quantity_done': C.dec(ln.quantity_done), 'remarks': ln.remarks or None}
            for ln in lines]
    totals = _line_totals(lines)
    return {
        'columns': cols,
        'rows': rows,
        'summary': {
            'report_date': C.isodate(dpr.report_date), 'status': dpr.get_status_display(),
            'weather': dpr.get_weather_display(), 'weather_lost_hours': C.dec(dpr.weather_lost_hours),
            'location_ref': dpr.location_ref or None,
            'headcount': totals['headcount'], 'labour_hours': _n(totals['labour_hours'], 3),
            'equipment_hours': _n(totals['equipment_hours'], 3),
            'quantity_done': _n(totals['quantity_done'], 3),
            'line_count': len(rows),
        },
        'meta': {'scope_ref': scope_ref, 'title': 'Daily Progress Report',
                 'summary_text': dpr.summary or None, 'issues_text': dpr.issues or None},
    }


def _periodic_dpr(params, user_companies, *, bucket, title):
    """Roll the site diary up into weekly (ISO) or monthly buckets."""
    scope_ref, _project, dprs = _dpr_window(params, user_companies)
    cols = [
        {'key': 'period', 'label': 'Period', 'type': 'string'},
        {'key': 'period_start', 'label': 'Start', 'type': 'date'},
        {'key': 'days_logged', 'label': 'Days Logged', 'type': 'number'},
        {'key': 'headcount', 'label': 'Headcount (sum)', 'type': 'number'},
        {'key': 'labour_hours', 'label': 'Labour (h)', 'type': 'number'},
        {'key': 'equipment_hours', 'label': 'Equipment (h)', 'type': 'number'},
        {'key': 'quantity_done', 'label': 'Qty Done', 'type': 'number'},
        {'key': 'weather_lost_hours', 'label': 'Weather Lost (h)', 'type': 'number'},
    ]
    dprs = list(dprs)
    if not dprs:
        return C.empty(cols, 'No daily progress reports in this window.',
                       scope_ref=scope_ref, title=title)
    agg = {}
    for dpr in dprs:
        if bucket == 'week':
            iso = dpr.report_date.isocalendar()
            key = f"{iso[0]}-W{iso[1]:02d}"
            start = dpr.report_date - timedelta(days=dpr.report_date.weekday())
        else:
            key = dpr.report_date.strftime('%Y-%m')
            start = dpr.report_date.replace(day=1)
        a = agg.setdefault(key, {'period_start': start, 'days': set(), 'headcount': 0,
                                 'labour_hours': 0.0, 'equipment_hours': 0.0,
                                 'quantity_done': 0.0, 'weather_lost_hours': 0.0})
        a['days'].add(dpr.report_date)
        a['weather_lost_hours'] += float(dpr.weather_lost_hours or 0)
        totals = _line_totals(dpr.lines.all())
        for k in ('headcount', 'labour_hours', 'equipment_hours', 'quantity_done'):
            a[k] += totals[k]
    rows = [{'period': k, 'period_start': C.isodate(v['period_start']),
             'days_logged': len(v['days']), 'headcount': v['headcount'],
             'labour_hours': _n(v['labour_hours'], 3),
             'equipment_hours': _n(v['equipment_hours'], 3),
             'quantity_done': _n(v['quantity_done'], 3),
             'weather_lost_hours': _n(v['weather_lost_hours'], 3)}
            for k, v in sorted(agg.items())]
    return {
        'columns': cols,
        'rows': rows,
        'summary': {
            'periods': len(rows),
            'days_logged': sum(r['days_logged'] for r in rows),
            'labour_hours': _n(sum(float(r['labour_hours']) for r in rows), 3),
            'equipment_hours': _n(sum(float(r['equipment_hours']) for r in rows), 3),
            'quantity_done': _n(sum(float(r['quantity_done']) for r in rows), 3),
            'weather_lost_hours': _n(sum(float(r['weather_lost_hours']) for r in rows), 3),
            'first_period': rows[0]['period'], 'latest_period': rows[-1]['period'],
        },
        'meta': {'scope_ref': scope_ref, 'title': title, 'bucket': bucket},
    }


@register('weekly_progress_report', 'Weekly Progress Report', 'progress',
          description="Site diary rolled up by ISO week: labour, equipment, output and weather loss.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='construction-site.view')
def weekly_progress_report(params, user_companies, request):
    return _periodic_dpr(params, user_companies, bucket='week', title='Weekly Progress Report')


@register('monthly_progress_report', 'Monthly Progress Report', 'progress',
          description="Site diary rolled up by calendar month: labour, equipment, output and weather loss.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='construction-site.view')
def monthly_progress_report(params, user_companies, request):
    return _periodic_dpr(params, user_companies, bucket='month', title='Monthly Progress Report')


@register('time_tracking_report', 'Time Tracking Report', 'progress',
          description="Hours logged on site per trade/resource, from the DPR labour and equipment lines.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='construction-site.view')
def time_tracking_report(params, user_companies, request):
    scope_ref, _project, dprs = _dpr_window(params, user_companies)
    cols = [
        {'key': 'trade_resource_ref', 'label': 'Trade / Resource', 'type': 'string'},
        {'key': 'line_type', 'label': 'Type', 'type': 'string'},
        {'key': 'days_logged', 'label': 'Days Logged', 'type': 'number'},
        {'key': 'headcount', 'label': 'Headcount (sum)', 'type': 'number'},
        {'key': 'hours', 'label': 'Hours', 'type': 'number'},
        {'key': 'avg_hours_per_day', 'label': 'Avg h/Day', 'type': 'number'},
    ]
    agg = {}
    for dpr in dprs:
        for ln in dpr.lines.all():
            if ln.line_type not in ('labour', 'equipment') or ln.hours is None:
                continue
            # Unnamed lines still carry hours; keep them rather than dropping the time.
            key = (ln.trade_resource_ref or '(unnamed)', ln.line_type)
            a = agg.setdefault(key, {'days': set(), 'headcount': 0, 'hours': 0.0})
            a['days'].add(dpr.report_date)
            a['headcount'] += int(ln.headcount or 0)
            a['hours'] += float(ln.hours)
    if not agg:
        return C.empty(cols, 'No labour or equipment hours logged in this window.',
                       scope_ref=scope_ref, title='Time Tracking')
    rows = []
    for (ref, line_type), v in sorted(agg.items(), key=lambda kv: -kv[1]['hours']):
        days = len(v['days'])
        rows.append({'trade_resource_ref': ref,
                     'line_type': dict(DPRLine.LINE_TYPE_CHOICES).get(line_type, line_type),
                     'days_logged': days, 'headcount': v['headcount'],
                     'hours': _n(v['hours'], 3),
                     'avg_hours_per_day': _n(v['hours'] / days, 2) if days else None})
    total_hours = sum(v['hours'] for v in agg.values())
    labour_hours = sum(v['hours'] for k, v in agg.items() if k[1] == 'labour')
    return {
        'columns': cols,
        'rows': rows,
        'summary': {
            'entries': len(rows), 'total_hours': _n(total_hours, 3),
            'labour_hours': _n(labour_hours, 3),
            'equipment_hours': _n(total_hours - labour_hours, 3),
            'top_by_hours': rows[0]['trade_resource_ref'],
        },
        'meta': {'scope_ref': scope_ref, 'title': 'Time Tracking'},
    }


@register('timesheet_analysis', 'Timesheet Analysis', 'progress',
          description="Per-day labour hours against headcount — hours per head, and the days that look short.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO,
                         'standard_day_hours': {'type': 'number', 'required': False,
                                                'label': 'Standard day (h)'}},
          required_permission='construction-site.view')
def timesheet_analysis(params, user_companies, request):
    scope_ref, _project, dprs = _dpr_window(params, user_companies)
    try:
        standard = float(params.get('standard_day_hours') or 8)
    except (TypeError, ValueError):
        standard = 8.0
    cols = [
        {'key': 'report_date', 'label': 'Date', 'type': 'date'},
        {'key': 'headcount', 'label': 'Headcount', 'type': 'number'},
        {'key': 'labour_hours', 'label': 'Labour (h)', 'type': 'number'},
        {'key': 'hours_per_head', 'label': 'Hours/Head', 'type': 'number'},
        {'key': 'weather_lost_hours', 'label': 'Weather Lost (h)', 'type': 'number'},
        {'key': 'flag', 'label': 'Flag', 'type': 'string'},
    ]
    rows, short_days, full_days = [], 0, 0
    total_hours = total_head = 0.0
    for dpr in dprs:
        totals = _line_totals(dpr.lines.all())
        head, hours = totals['headcount'], totals['labour_hours']
        # A day with no labour line is a day nobody filled in, not a zero-hour day.
        per_head = (hours / head) if head else None
        if per_head is None:
            flag = 'No labour logged'
        elif per_head < standard * 0.75:
            flag = 'Short day'
            short_days += 1
        else:
            flag = 'Full day'
            full_days += 1
        rows.append({'report_date': C.isodate(dpr.report_date), 'headcount': head or None,
                     'labour_hours': _n(hours, 3) if head else None,
                     'hours_per_head': _n(per_head, 2) if per_head is not None else None,
                     'weather_lost_hours': C.dec(dpr.weather_lost_hours), 'flag': flag})
        if head:
            total_hours += hours
            total_head += head
    if not rows:
        return C.empty(cols, 'No daily progress reports in this window.',
                       scope_ref=scope_ref, title='Timesheet Analysis')
    return {
        'columns': cols,
        'rows': rows,
        'summary': {
            'days': len(rows), 'days_with_labour': full_days + short_days,
            'short_days': short_days, 'full_days': full_days,
            'standard_day_hours': _n(standard, 2),
            'avg_hours_per_head': _n(total_hours / total_head, 2) if total_head else None,
            'total_labour_hours': _n(total_hours, 3),
        },
        'meta': {'scope_ref': scope_ref, 'title': 'Timesheet Analysis'},
    }
