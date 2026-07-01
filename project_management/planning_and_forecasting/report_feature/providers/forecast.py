"""
Phase 9 · Part 6 — Forecast category providers.

Predictive reports over the Phase-4 facts (``ForecastSnapshot``, ``SimulationRun``,
``BurnSeries``) and the Phase-3 ``RollingForecast``. Delivery probability comes from
the Monte-Carlo run percentiles (no recomputation).
"""

from ...models import ForecastSnapshot, SimulationRun, BurnSeries, ProjectBudget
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
