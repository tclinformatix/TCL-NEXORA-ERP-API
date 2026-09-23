"""
Phase 9 · Part 6 — Forecast category providers.

Predictive reports over the Phase-4 facts (``ForecastSnapshot``, ``SimulationRun``,
``BurnSeries``) and the Phase-3 ``RollingForecast``. Delivery probability comes from
the Monte-Carlo run percentiles (no recomputation).
"""

from datetime import date

from ...models import (ForecastSnapshot, SimulationRun, BurnSeries, ProjectBudget,
                       CapacityBucket, PlanVariance, ProductivityNorm, DPRLine)
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_PROJECT = {'type': 'string', 'required': True, 'label': 'Project code'}


@register('completion_forecast', 'Completion Forecast', 'forecast',
          description="Projected finish + progress + SPI from the latest EVM snapshot.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def completion_forecast(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    snap = schedule.forecasts.order_by('-snapshot_date').first()
    if not snap:
        return C.empty(cols, 'No forecast snapshot yet.', scope_ref=scope_ref, title='Completion Forecast')
    rows = [
        {'metric': 'forecasted_end_date', 'value': C.isodate(snap.forecasted_end_date)},
        {'metric': 'overall_progress', 'value': C.dec(snap.overall_progress_percentage)},
        {'metric': 'spi', 'value': C.dec(snap.schedule_performance_index)},
        {'metric': 'schedule_variance_days', 'value': snap.schedule_variance_days},
        {'metric': 'velocity', 'value': C.dec(snap.velocity)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'snapshot_date': C.isodate(snap.snapshot_date),
                        'planned_end': C.isodate(schedule.planning_end_date)},
            'meta': {'scope_ref': scope_ref, 'title': 'Completion Forecast'}}


@register('delivery_probability', 'Delivery Probability', 'forecast',
          description="Monte-Carlo finish-date percentiles (P10/P50/P80/P90) from the latest run.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def delivery_probability(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [{'key': 'percentile', 'label': 'Percentile', 'type': 'string'},
            {'key': 'finish_date', 'label': 'Finish Date', 'type': 'date'}]
    run = (SimulationRun.objects.filter(schedule=schedule, status='done')
           .order_by('-run_at').first())
    if not run:
        return C.empty(cols, 'No completed simulation run.', scope_ref=scope_ref,
                       title='Delivery Probability')
    rows = [
        {'percentile': 'P10', 'finish_date': C.isodate(run.p10_finish)},
        {'percentile': 'P50', 'finish_date': C.isodate(run.p50_finish)},
        {'percentile': 'P80', 'finish_date': C.isodate(run.p80_finish)},
        {'percentile': 'P90', 'finish_date': C.isodate(run.p90_finish)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'iterations': run.iterations, 'method': run.method,
                        'mean_finish': C.isodate(run.mean_finish),
                        'std_dev_days': C.dec(run.std_dev_days)},
            'meta': {'scope_ref': scope_ref, 'title': 'Delivery Probability'}}


@register('burn_rate_forecast', 'Burn Rate Forecast', 'forecast',
          description="Burn series (planned vs actual vs remaining) over time.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'series_type': {'type': 'string', 'required': False,
                                         'choices': ['burn_down', 'burn_up', 's_curve']}},
          required_permission='schedule-forecast.view')
def burn_rate_forecast(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    series_type = params.get('series_type', 'burn_down')
    points = (BurnSeries.objects.filter(schedule=schedule, series_type=series_type)
              .order_by('as_of_date'))
    cols = [
        {'key': 'as_of_date', 'label': 'Date', 'type': 'date'},
        {'key': 'planned_value', 'label': 'Planned', 'type': 'number'},
        {'key': 'actual_value', 'label': 'Actual', 'type': 'number'},
        {'key': 'remaining', 'label': 'Remaining', 'type': 'number'},
        {'key': 'velocity', 'label': 'Velocity', 'type': 'number'},
    ]
    if not points:
        return C.empty(cols, f"No '{series_type}' series yet.", scope_ref=scope_ref,
                       title='Burn Rate Forecast')
    rows = [{'as_of_date': C.isodate(p.as_of_date), 'planned_value': C.dec(p.planned_value),
             'actual_value': C.dec(p.actual_value), 'remaining': C.dec(p.remaining),
             'velocity': C.dec(p.velocity)} for p in points]
    return {'columns': cols, 'rows': rows,
            'summary': {'series_type': series_type, 'points': len(rows)},
            'meta': {'scope_ref': scope_ref, 'title': 'Burn Rate Forecast'}}


@register('budget_forecast', 'Budget Forecast', 'forecast',
          description="Latest rolling forecast EAC/ETC vs BAC for the project budget.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def budget_forecast(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    budget = (ProjectBudget.objects.filter(project__project_code=scope_ref)
              .order_by('-created_at').first())
    rolling = budget.rolling_forecasts.order_by('-as_of_date').first() if budget else None
    if not rolling:
        return C.empty(cols, 'No rolling forecast yet.', scope_ref=scope_ref, title='Budget Forecast')
    rows = [
        {'metric': 'bac', 'value': C.dec(rolling.bac_base)},
        {'metric': 'actual', 'value': C.dec(rolling.actual_base)},
        {'metric': 'etc', 'value': C.dec(rolling.etc_base)},
        {'metric': 'eac', 'value': C.dec(rolling.eac_base)},
        {'metric': 'cpi', 'value': C.dec(rolling.cpi)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'as_of_date': C.isodate(rolling.as_of_date), 'method': rolling.method},
            'meta': {'scope_ref': scope_ref, 'title': 'Budget Forecast'}}


# ---------------------------------------------------------------------------
# Forward-looking cuts of the Phase-2/3/4 facts
#
# These deliberately start at today: ``capacity_forecast`` and
# ``cash_flow_projection`` show the whole plan including what has already
# happened, which is the right view for reconciliation but the wrong one for
# "what is coming". Same rows, windowed forward, plus the one derived number each
# view is actually consulted for (the first overallocated day, the cash trough,
# the drift in finish variance, the productivity stretch factor).
# ---------------------------------------------------------------------------

_DATE_FROM = {'type': 'date', 'required': False, 'label': 'From'}
_DATE_TO = {'type': 'date', 'required': False, 'label': 'To'}


@register('resource_forecast', 'Resource Forecast', 'forecast',
          description="Capacity buckets from today forward: demand against availability, "
                      "and the first day demand outruns it.",
          params_schema={'company_id': _COMPANY, 'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='resource-planning.view')
def resource_forecast(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    start = params.get('date_from') or date.today().isoformat()
    qs = CapacityBucket.objects.filter(plan__company_id=company_id, bucket_date__gte=start)
    date_to = params.get('date_to')
    if date_to:
        qs = qs.filter(bucket_date__lte=date_to)
    cols = [
        {'key': 'bucket_date', 'label': 'Period', 'type': 'date'},
        {'key': 'available_hours', 'label': 'Available (h)', 'type': 'number'},
        {'key': 'demand_hours', 'label': 'Demand (h)', 'type': 'number'},
        {'key': 'net_hours', 'label': 'Net (h)', 'type': 'number'},
        {'key': 'overallocation_hours', 'label': 'Overallocation (h)', 'type': 'number'},
    ]
    agg = {}
    for b in qs:
        a = agg.setdefault(b.bucket_date, {'available': 0.0, 'demand': 0.0, 'over': 0.0})
        a['available'] += float(b.available_hours or 0)
        a['demand'] += float(b.demand_hours or 0)
        a['over'] += float(b.overallocation_hours or 0)
    if not agg:
        return C.empty(cols, 'No capacity buckets ahead of this date — generate a capacity plan first.',
                       company_id=str(company_id), title='Resource Forecast')
    rows = [{'bucket_date': C.isodate(d), 'available_hours': str(round(v['available'], 3)),
             'demand_hours': str(round(v['demand'], 3)),
             'net_hours': str(round(v['available'] - v['demand'], 3)),
             'overallocation_hours': str(round(v['over'], 3))}
            for d, v in sorted(agg.items())]
    short = [r for r in rows if float(r['net_hours']) < 0]
    tot_avail = sum(float(r['available_hours']) for r in rows)
    tot_demand = sum(float(r['demand_hours']) for r in rows)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'periods': len(rows), 'from': rows[0]['bucket_date'], 'to': rows[-1]['bucket_date'],
            'available_hours': str(round(tot_avail, 3)),
            'demand_hours': str(round(tot_demand, 3)),
            'net_hours': str(round(tot_avail - tot_demand, 3)),
            'periods_short': len(short),
            'first_short_period': short[0]['bucket_date'] if short else None,
            'peak_shortfall_hours': (str(round(min(float(r['net_hours']) for r in short), 3))
                                     if short else None),
        },
        'meta': {'company_id': str(company_id), 'title': 'Resource Forecast', 'from_date': start},
    }


@register('cashflow_forecast', 'Cash Flow Forecast', 'forecast',
          description="Cash buckets from today forward, with the projected trough and the first "
                      "period the cumulative position turns negative.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT,
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='budget-planning.view')
def cashflow_forecast(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    cols = [
        {'key': 'bucket_date', 'label': 'Period', 'type': 'date'},
        {'key': 'inflow', 'label': 'Inflow', 'type': 'number'},
        {'key': 'outflow', 'label': 'Outflow', 'type': 'number'},
        {'key': 'net', 'label': 'Net', 'type': 'number'},
        {'key': 'cumulative', 'label': 'Cumulative', 'type': 'number'},
    ]
    budget = ProjectBudget.objects.filter(project__project_code=scope_ref).order_by('-created_at').first()
    plan = budget.cashflow_plans.order_by('-created_at').first() if budget else None
    if not plan:
        return C.empty(cols, 'No cashflow plan for this project — generate one from the budget.',
                       scope_ref=scope_ref, title='Cash Flow Forecast')
    start = params.get('date_from') or date.today().isoformat()
    buckets = plan.buckets.filter(bucket_date__gte=start)
    date_to = params.get('date_to')
    if date_to:
        buckets = buckets.filter(bucket_date__lte=date_to)
    buckets = list(buckets.order_by('bucket_date'))
    if not buckets:
        return C.empty(cols, 'The cashflow plan has no periods left ahead of this date.',
                       scope_ref=scope_ref, title='Cash Flow Forecast')
    rows = [{'bucket_date': C.isodate(b.bucket_date), 'inflow': C.dec(b.inflow_amount),
             'outflow': C.dec(b.outflow_amount), 'net': C.dec(b.net_amount),
             'cumulative': C.dec(b.cumulative_amount)} for b in buckets]
    trough = min(buckets, key=lambda b: b.cumulative_amount)
    negative = next((b for b in buckets if b.cumulative_amount < 0), None)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'periods': len(rows), 'from': rows[0]['bucket_date'], 'to': rows[-1]['bucket_date'],
            'inflow': str(sum(b.inflow_amount for b in buckets)),
            'outflow': str(sum(b.outflow_amount for b in buckets)),
            'net': str(sum(b.net_amount for b in buckets)),
            'closing_cumulative': C.dec(buckets[-1].cumulative_amount),
            'trough_amount': C.dec(trough.cumulative_amount),
            'trough_period': C.isodate(trough.bucket_date),
            # None means the plan never goes cash-negative in this window, not "period zero".
            'first_negative_period': C.isodate(negative.bucket_date) if negative else None,
        },
        'meta': {'scope_ref': scope_ref, 'title': 'Cash Flow Forecast', 'from_date': start},
    }


@register('schedule_variance_forecast', 'Schedule Variance Forecast', 'forecast',
          description="How the schedule-level finish variance has moved over successive "
                      "recomputes, and where the drift points.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def schedule_variance_forecast(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [
        {'key': 'as_of_date', 'label': 'As Of', 'type': 'date'},
        {'key': 'start_variance_days', 'label': 'Start Var (d)', 'type': 'number'},
        {'key': 'finish_variance_days', 'label': 'Finish Var (d)', 'type': 'number'},
        {'key': 'duration_variance_days', 'label': 'Duration Var (d)', 'type': 'number'},
        {'key': 'progress_variance', 'label': 'Progress Var', 'type': 'number'},
        {'key': 'cost_variance', 'label': 'Cost Var', 'type': 'number'},
    ]
    # task=None is the rolled-up, schedule-level row the service writes per recompute.
    series = list(PlanVariance.objects.filter(schedule=schedule, task__isnull=True)
                  .order_by('as_of_date'))
    if not series:
        return C.empty(cols, 'No plan-variance rows yet — baseline the schedule and recompute.',
                       scope_ref=scope_ref, title='Schedule Variance Forecast')
    rows = [{'as_of_date': C.isodate(v.as_of_date),
             'start_variance_days': v.start_variance_days,
             'finish_variance_days': v.finish_variance_days,
             'duration_variance_days': v.duration_variance_days,
             'progress_variance': C.dec(v.progress_variance),
             'cost_variance': C.dec(v.cost_variance)} for v in series]
    first, latest = series[0], series[-1]
    change = latest.finish_variance_days - first.finish_variance_days
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'points': len(rows),
            'first_as_of': C.isodate(first.as_of_date), 'latest_as_of': C.isodate(latest.as_of_date),
            'first_finish_variance_days': first.finish_variance_days,
            'latest_finish_variance_days': latest.finish_variance_days,
            'change_days': change,
            # One point is a reading, not a trend.
            'direction': ('insufficient_history' if len(series) < 2
                          else 'slipping' if change < 0 else 'recovering' if change > 0 else 'stable'),
            'worst_finish_variance_days': min(v.finish_variance_days for v in series),
        },
        'meta': {'scope_ref': scope_ref, 'title': 'Schedule Variance Forecast',
                 'sign_convention': 'negative finish variance = later than baseline'},
    }


@register('productivity_forecast', 'Productivity Forecast', 'forecast',
          description="Measured daily output against the crew norm per BOQ line — the stretch "
                      "factor to apply to durations planned on the norm.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
                         'date_from': _DATE_FROM, 'date_to': _DATE_TO},
          required_permission='resource-planning.view')
def productivity_forecast(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    cols = [
        {'key': 'crew_definition', 'label': 'Crew', 'type': 'string'},
        {'key': 'boq_line', 'label': 'BOQ Line', 'type': 'string'},
        {'key': 'expected_per_day', 'label': 'Norm / Day', 'type': 'number'},
        {'key': 'days_measured', 'label': 'Days Measured', 'type': 'number'},
        {'key': 'measured_per_day', 'label': 'Measured / Day', 'type': 'number'},
        {'key': 'achievement_pct', 'label': 'Achievement %', 'type': 'number'},
        {'key': 'stretch_factor', 'label': 'Stretch ×', 'type': 'number'},
    ]
    norms = (ProductivityNorm.objects.filter(company_id=company_id, is_active=True,
                                             boq_line__isnull=False)
             .select_related('boq_line').order_by('crew_definition'))
    if not norms:
        return C.empty(cols, 'No active productivity norms are linked to a BOQ line.',
                       company_id=str(company_id), title='Productivity Forecast')

    lines = DPRLine.objects.filter(line_type='work_done', boq_line__isnull=False,
                                   quantity_done__isnull=False,
                                   dpr__company_id=company_id)
    scope_ref = params.get('scope_ref')
    if scope_ref:
        lines = lines.filter(dpr__project=C.resolve_project(scope_ref, user_companies))
    date_from, date_to = params.get('date_from'), params.get('date_to')
    if date_from:
        lines = lines.filter(dpr__report_date__gte=date_from)
    if date_to:
        lines = lines.filter(dpr__report_date__lte=date_to)
    measured = {}
    for ln in lines.select_related('dpr'):
        m = measured.setdefault(ln.boq_line_id, {'qty': 0.0, 'days': set()})
        m['qty'] += float(ln.quantity_done)
        m['days'].add(ln.dpr.report_date)

    rows = []
    for norm in norms:
        m = measured.get(norm.boq_line_id)
        expected = float(norm.expected_output_per_day or 0)
        days = len(m['days']) if m else 0
        # A norm nobody has worked against yet has no achievement — not 0%.
        per_day = (m['qty'] / days) if days else None
        achievement = (per_day / expected * 100) if per_day is not None and expected else None
        rows.append({
            'crew_definition': norm.crew_definition,
            'boq_line': str(norm.boq_line) if norm.boq_line else None,
            'expected_per_day': C.dec(norm.expected_output_per_day),
            'days_measured': days or None,
            'measured_per_day': str(round(per_day, 3)) if per_day is not None else None,
            'achievement_pct': str(round(achievement, 2)) if achievement is not None else None,
            # How much longer a duration planned on the norm will actually take.
            'stretch_factor': (str(round(expected / per_day, 3))
                               if per_day and expected else None),
        })
    scored = [r for r in rows if r['achievement_pct'] is not None]
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'norms': len(rows), 'norms_measured': len(scored),
            'norms_unmeasured': len(rows) - len(scored),
            'avg_achievement_pct': (str(round(sum(float(r['achievement_pct']) for r in scored)
                                              / len(scored), 2)) if scored else None),
            'below_norm': sum(1 for r in scored if float(r['achievement_pct']) < 100),
            'worst': (min(scored, key=lambda r: float(r['achievement_pct']))['crew_definition']
                      if scored else None),
        },
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref,
                 'title': 'Productivity Forecast'},
    }
