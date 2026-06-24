"""
Phase 9 · Part 5 — Financial category providers.

Cost/cashflow/EVM reports read the Phase-3 budget facts (``BudgetLine``,
``BudgetVariance``, ``CashflowBucket``, ``RollingForecast``) and the Phase-4 EVM
fact (``ForecastSnapshot``). They reuse the exact rows the dashboard cost/cash
sections read, so the figures reconcile (single source of truth). ``budget_vs_actual``
lives in ``demo.py`` (Part 1).
"""

from ...models import ProjectBudget, BudgetLine, ForecastSnapshot
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_PROJECT = {'type': 'string', 'required': True, 'label': 'Project code'}


def _current_version(project):
    """The baseline/current/latest budget version for a project (or (None, None))."""
    budget = (ProjectBudget.objects.filter(project__project_code=project)
              .order_by('-created_at').first())
    if not budget:
        return None, None
    version = (budget.versions.filter(is_baseline=True).first()
               or budget.versions.filter(is_current=True).first()
               or budget.versions.order_by('-version_no').first())
    return budget, version


@register('cost_breakdown', 'Cost Breakdown Structure', 'financial',
          description="Planned budget grouped by cost type for the current/baseline version.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def cost_breakdown(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    cols = [
        {'key': 'cost_type', 'label': 'Cost Type', 'type': 'string'},
        {'key': 'planned_base', 'label': 'Planned', 'type': 'number'},
        {'key': 'line_count', 'label': 'Lines', 'type': 'number'},
    ]
    budget, version = _current_version(scope_ref)
    if not version:
        return C.empty(cols, 'No budget version for project.', scope_ref=scope_ref)
    grouped = {}
    for line in BudgetLine.objects.filter(version=version):
        agg = grouped.setdefault(line.cost_type, {'planned': 0, 'count': 0})
        agg['planned'] += float(line.planned_amount_base or 0)
        agg['count'] += 1
    rows = [{'cost_type': ct, 'planned_base': str(round(v['planned'], 3)), 'line_count': v['count']}
            for ct, v in sorted(grouped.items())]
    total = round(sum(v['planned'] for v in grouped.values()), 3)
    return {'columns': cols, 'rows': rows,
            'summary': {'total_planned_base': str(total), 'version_no': version.version_no},
            'meta': {'scope_ref': scope_ref, 'title': 'Cost Breakdown Structure'}}


@register('cash_flow_projection', 'Cash Flow Projection', 'financial',
          description="Time-phased inflow/outflow/net/cumulative buckets for the latest plan.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def cash_flow_projection(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    cols = [
        {'key': 'bucket_date', 'label': 'Period', 'type': 'date'},
        {'key': 'inflow', 'label': 'Inflow', 'type': 'number'},
        {'key': 'outflow', 'label': 'Outflow', 'type': 'number'},
        {'key': 'net', 'label': 'Net', 'type': 'number'},
        {'key': 'cumulative', 'label': 'Cumulative', 'type': 'number'},
    ]
    budget, _version = _current_version(scope_ref)
    plan = budget.cashflow_plans.order_by('-created_at').first() if budget else None
    if not plan:
        return C.empty(cols, 'No cashflow plan for project.', scope_ref=scope_ref)
    buckets = list(plan.buckets.order_by('bucket_date'))
    rows = [{'bucket_date': C.isodate(b.bucket_date), 'inflow': C.dec(b.inflow_amount),
             'outflow': C.dec(b.outflow_amount), 'net': C.dec(b.net_amount),
             'cumulative': C.dec(b.cumulative_amount)} for b in buckets]
    return {'columns': cols, 'rows': rows,
            'summary': {'buckets': len(rows),
                        'closing_cumulative': C.dec(buckets[-1].cumulative_amount) if buckets else None},
            'meta': {'scope_ref': scope_ref, 'title': 'Cash Flow Projection'}}


@register('evm_report', 'Earned Value Management (EVM)', 'financial',
          description="Latest EVM snapshot: PV/EV/AC, SPI/CPI, EAC/ETC/VAC, CV.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def evm_report(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    snap = schedule.forecasts.order_by('-snapshot_date').first()
    if not snap:
        return C.empty(cols, 'No EVM snapshot — compute EVM first.',
                       scope_ref=scope_ref, title='EVM')
    rows = [
        {'metric': 'planned_value', 'value': C.dec(snap.planned_value)},
        {'metric': 'earned_value', 'value': C.dec(snap.earned_value)},
        {'metric': 'actual_cost', 'value': C.dec(snap.actual_cost)},
        {'metric': 'spi', 'value': C.dec(snap.schedule_performance_index)},
        {'metric': 'cpi', 'value': C.dec(snap.cost_performance_index)},
        {'metric': 'eac', 'value': C.dec(snap.estimate_at_completion)},
        {'metric': 'etc', 'value': C.dec(snap.estimate_to_complete)},
        {'metric': 'vac', 'value': C.dec(snap.vac)},
        {'metric': 'cost_variance', 'value': C.dec(snap.cost_variance)},
        {'metric': 'tcpi', 'value': C.dec(snap.tcpi)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'snapshot_date': C.isodate(snap.snapshot_date), 'method': snap.method,
                        'overall_progress': C.dec(snap.overall_progress_percentage)},
            'meta': {'scope_ref': scope_ref, 'title': 'Earned Value Management'}}


@register('forecast_cost', 'Forecast Cost Report', 'financial',
          description="Latest rolling forecast: BAC, actual, CPI, ETC, EAC and method.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def forecast_cost(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    cols = [{'key': 'metric', 'label': 'Metric', 'type': 'string'},
            {'key': 'value', 'label': 'Value', 'type': 'string'}]
    budget, _version = _current_version(scope_ref)
    rolling = budget.rolling_forecasts.order_by('-as_of_date').first() if budget else None
    if not rolling:
        return C.empty(cols, 'No rolling forecast — recompute first.',
                       scope_ref=scope_ref, title='Forecast Cost')
    rows = [
        {'metric': 'bac', 'value': C.dec(rolling.bac_base)},
        {'metric': 'actual', 'value': C.dec(rolling.actual_base)},
        {'metric': 'cpi', 'value': C.dec(rolling.cpi)},
        {'metric': 'etc', 'value': C.dec(rolling.etc_base)},
        {'metric': 'eac', 'value': C.dec(rolling.eac_base)},
    ]
    return {'columns': cols, 'rows': rows,
            'summary': {'as_of_date': C.isodate(rolling.as_of_date), 'method': rolling.method,
                        'confidence': C.dec(rolling.confidence)},
            'meta': {'scope_ref': scope_ref, 'title': 'Forecast Cost'}}
