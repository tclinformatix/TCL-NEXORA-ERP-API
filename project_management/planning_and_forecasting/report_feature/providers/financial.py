"""
Phase 9 · Part 5 — Financial category providers.

Cost/cashflow/EVM reports read the Phase-3 budget facts (``BudgetLine``,
``BudgetVariance``, ``CashflowBucket``, ``RollingForecast``) and the Phase-4 EVM
fact (``ForecastSnapshot``). They reuse the exact rows the dashboard cost/cash
sections read, so the figures reconcile (single source of truth). ``budget_vs_actual``
lives in ``demo.py`` (Part 1).
"""

from django.db.models import Q

from project_management.models import Project

from ...engine_core.wip.report import build_wip_report
from ...models import ProjectBudget, BudgetLine, ForecastSnapshot, BudgetVariance
from ...models.budget import COST_TYPE_CHOICES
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


# ---------------------------------------------------------------------------
# Single-index trend reports.
#
# `evm_report` above answers "where does this project stand right now" in one
# column of ten metrics. These answer the other question a PM asks -- "which way
# is it moving" -- by walking the ForecastSnapshot series for one index. Same
# fact, same numbers; only the slice differs, so nothing here re-derives EVM
# maths.
# ---------------------------------------------------------------------------

_TREND_COLUMNS = [
    {'key': 'snapshot_date', 'label': 'As of', 'type': 'date'},
    {'key': 'value', 'label': 'Value', 'type': 'string'},
    {'key': 'method', 'label': 'Method', 'type': 'string'},
]


def _index_trend(params, user_companies, *, field, title, empty_message):
    """One ForecastSnapshot attribute over time, oldest first."""
    scope_ref = C.require(params, 'scope_ref')
    _project, schedule = C.require_schedule(scope_ref, user_companies)
    snaps = list(schedule.forecasts.order_by('snapshot_date'))
    rows, values = [], []
    for snap in snaps:
        raw = getattr(snap, field, None)
        if raw is None:
            continue
        rows.append({'snapshot_date': C.isodate(snap.snapshot_date),
                     'value': C.dec(raw), 'method': snap.method})
        values.append(float(raw))
    if not rows:
        return C.empty(_TREND_COLUMNS, empty_message, scope_ref=scope_ref, title=title)
    first, last = values[0], values[-1]
    summary = {
        'latest': rows[-1]['value'],
        'first': rows[0]['value'],
        'change': str(round(last - first, 4)),
        # Which way it moved, stated rather than left to the reader's arithmetic.
        'direction': 'improving' if last > first else ('worsening' if last < first else 'flat'),
        'points': len(rows),
        'min': str(round(min(values), 4)),
        'max': str(round(max(values), 4)),
    }
    return {'columns': _TREND_COLUMNS, 'rows': rows, 'summary': summary,
            'meta': {'scope_ref': scope_ref, 'title': title, 'metric': field}}


@register('cpi_report', 'CPI Report', 'financial',
          description="Cost Performance Index over time from the EVM snapshot series.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def cpi_report(params, user_companies, request):
    return _index_trend(params, user_companies, field='cost_performance_index',
                        title='CPI Report',
                        empty_message='No EVM snapshot carries a CPI — link a budget and recompute EVM.')


@register('spi_report', 'SPI Report', 'financial',
          description="Schedule Performance Index over time from the EVM snapshot series.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='schedule-forecast.view')
def spi_report(params, user_companies, request):
    return _index_trend(params, user_companies, field='schedule_performance_index',
                        title='SPI Report',
                        empty_message='No EVM snapshot — compute EVM first.')


@register('eac_report', 'Estimate at Completion (EAC)', 'financial',
          description="Estimate at completion over time from the EVM snapshot series.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def eac_report(params, user_companies, request):
    return _index_trend(params, user_companies, field='estimate_at_completion',
                        title='Estimate at Completion',
                        empty_message='No EVM snapshot carries an EAC — link a budget and recompute EVM.')


@register('etc_report', 'Estimate to Complete (ETC)', 'financial',
          description="Estimate to complete over time from the EVM snapshot series.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def etc_report(params, user_companies, request):
    return _index_trend(params, user_companies, field='estimate_to_complete',
                        title='Estimate to Complete',
                        empty_message='No EVM snapshot carries an ETC — link a budget and recompute EVM.')


@register('vac_report', 'Variance at Completion (VAC)', 'financial',
          description="Variance at completion over time from the EVM snapshot series.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def vac_report(params, user_companies, request):
    return _index_trend(params, user_companies, field='vac',
                        title='Variance at Completion',
                        empty_message='No EVM snapshot carries a VAC — link a budget and recompute EVM.')


# ---------------------------------------------------------------------------
# Cost-type slices + profitability
#
# ``labor_cost_analysis`` and ``procurement_cost_report`` are the same report over
# two slices of ``COST_TYPE_CHOICES``: the planned lines of that type, standing
# against the materialised planned/committed/actual fact ``BudgetVariance`` that
# ``sync-actuals`` refreshes. Neither re-adds actuals itself.
# ---------------------------------------------------------------------------

_COST_TYPE_COLUMNS = [
    {'key': 'cost_type', 'label': 'Cost Type', 'type': 'string'},
    {'key': 'description', 'label': 'Description', 'type': 'string'},
    {'key': 'cost_center', 'label': 'Cost Center', 'type': 'string'},
    {'key': 'quantity', 'label': 'Qty', 'type': 'number'},
    {'key': 'unit_rate', 'label': 'Unit Rate', 'type': 'number'},
    {'key': 'planned_base', 'label': 'Planned', 'type': 'number'},
]


def _cost_type_slice(params, user_companies, *, cost_types, title, empty_message):
    scope_ref = C.require(params, 'scope_ref')
    C.resolve_project(scope_ref, user_companies)
    _budget, version = _current_version(scope_ref)
    if not version:
        return C.empty(_COST_TYPE_COLUMNS, 'No budget version for this project yet.',
                       scope_ref=scope_ref, title=title)
    lines = (version.lines.filter(cost_type__in=cost_types)
             .select_related('cost_center').order_by('sort_order'))
    labels = dict(COST_TYPE_CHOICES)
    rows = [{'cost_type': labels.get(ln.cost_type, ln.cost_type),
             'description': ln.description, 'quantity': C.dec(ln.quantity),
             'cost_center': ln.cost_center.name if ln.cost_center else None,
             'unit_rate': C.dec(ln.unit_rate), 'planned_base': C.dec(ln.planned_amount_base)}
            for ln in lines]
    if not rows:
        return C.empty(_COST_TYPE_COLUMNS, empty_message, scope_ref=scope_ref, title=title)
    planned = sum(float(ln.planned_amount_base or 0) for ln in lines)
    version_total = float(version.total_planned_cost or 0)
    summary = {'line_count': len(rows), 'planned_base': str(round(planned, 3)),
               'version_no': version.version_no,
               'share_of_budget_pct': (str(round(planned / version_total * 100, 2))
                                       if version_total else None)}
    # The committed/actual side only exists once sync-actuals has run.
    latest = (BudgetVariance.objects.filter(version=version, cost_type__in=cost_types)
              .order_by('-as_of_date'))
    latest_date = latest.first().as_of_date if latest.exists() else None
    if latest_date:
        committed = actual = 0.0
        for v in latest.filter(as_of_date=latest_date):
            committed += float(v.committed_base or 0)
            actual += float(v.actual_base or 0)
        summary.update({
            'as_of_date': C.isodate(latest_date),
            'committed_base': str(round(committed, 3)),
            'actual_base': str(round(actual, 3)),
            'variance_base': str(round(planned - (committed + actual), 3)),
            'consumed_pct': (str(round((committed + actual) / planned * 100, 2))
                             if planned else None),
        })
    else:
        summary['actuals_status'] = 'Not synced — planned figures only.'
    return {'columns': _COST_TYPE_COLUMNS, 'rows': rows, 'summary': summary,
            'meta': {'scope_ref': scope_ref, 'title': title,
                     'cost_types': list(cost_types)}}


@register('labor_cost_analysis', 'Labor Cost Analysis', 'financial',
          description="Planned labour lines on the current budget version, against committed and actual labour cost.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def labor_cost_analysis(params, user_companies, request):
    return _cost_type_slice(params, user_companies, cost_types=('labor',),
                            title='Labor Cost Analysis',
                            empty_message='No labour lines on the current budget version.')


@register('procurement_cost_report', 'Procurement Cost Report', 'financial',
          description="Planned material/procurement and subcontract lines, against committed and actual cost.",
          params_schema={'company_id': _COMPANY, 'scope_ref': _PROJECT},
          required_permission='budget-planning.view')
def procurement_cost_report(params, user_companies, request):
    return _cost_type_slice(params, user_companies, cost_types=('procurement', 'subcontract'),
                            title='Procurement Cost Report',
                            empty_message='No procurement or subcontract lines on the current budget version.')


@register('profitability_analysis', 'Profitability Analysis', 'financial',
          description="Contract value, earned revenue, cost to date and gross profit per project "
                      "— the WIP report's profitability block, across the company.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'}},
          required_permission='budget-planning.view')
def profitability_analysis(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    scope_ref = params.get('scope_ref')
    cols = [
        {'key': 'project_code', 'label': 'Project', 'type': 'string'},
        {'key': 'project_name', 'label': 'Name', 'type': 'string'},
        {'key': 'contract_no', 'label': 'Contract', 'type': 'string'},
        {'key': 'contract_value', 'label': 'Contract Value', 'type': 'number'},
        {'key': 'percent_complete', 'label': '% Complete', 'type': 'number'},
        {'key': 'earned_revenue', 'label': 'Earned Revenue', 'type': 'number'},
        {'key': 'costs_to_date', 'label': 'Cost to Date', 'type': 'number'},
        {'key': 'gross_profit_to_date', 'label': 'GP to Date', 'type': 'number'},
        {'key': 'estimated_gross_profit', 'label': 'Est. GP at Completion', 'type': 'number'},
        {'key': 'margin_pct', 'label': 'Margin %', 'type': 'number'},
    ]
    if scope_ref:
        projects = [C.resolve_project(scope_ref, user_companies)]
    else:
        # Only projects that carry a contract or a budget: profitability is measured
        # against one or the other, so the rest would be rows of nulls — and the WIP
        # gather below is several queries per project, which is not worth spending
        # on a project that has nothing to say.
        projects = list(Project.objects.filter(project_type__company__id=company_id)
                        .filter(Q(contracts__isnull=False) | Q(budgets__isnull=False))
                        .distinct().order_by('project_code'))
    if not projects:
        return C.empty(cols, 'No project in this company has a contract or a budget yet.',
                       company_id=str(company_id), title='Profitability Analysis')

    # Reuse the WIP engine rather than re-deriving earned revenue or gross profit:
    # these must reconcile with the Construction > WIP tab to the paisa.
    from ...wip_feature.utils.wip_report_utils import WIPReportUtils
    from ...models import Contract
    wip = WIPReportUtils(request)

    rows, no_contract = [], 0
    for project in projects:
        contract = (Contract.objects.filter(project=project)
                    .exclude(status__in=['draft', 'rejected', 'cancelled'])
                    .order_by('-created_at').first()
                    or Contract.objects.filter(project=project).order_by('-created_at').first())
        capitalized, relieved, _outstanding = wip._project_wip(project)
        original_cost, revised_cost, _rf = wip._estimates(project)
        billed_revenue, _billed_net = wip._billed_to_date(contract)
        report = build_wip_report(
            # None, not zero — a project with no contract has no profit figure yet.
            contract_value=(contract.contract_value if contract else None),
            original_estimated_cost=original_cost,
            revised_estimated_cost=revised_cost,
            costs_to_date=capitalized,
            committed_costs=wip._committed_costs(project),
            billed_to_date=billed_revenue,
            revenue_received_to_date=wip._revenue_received(contract),
            wip_outstanding=(capitalized - relieved),
            wip_relieved=relieved,
        )
        if not contract:
            no_contract += 1
        cv = report['total_contract_value']
        gp = report['gross_profit_to_date']
        rows.append({
            'project_code': project.project_code, 'project_name': project.project_name,
            'contract_no': contract.contract_no if contract else None,
            'contract_value': C.dec(cv) if contract else None,
            'percent_complete': C.dec(report['percent_complete']),
            'earned_revenue': C.dec(report['earned_revenue']),
            'costs_to_date': C.dec(report['total_costs_to_date']),
            'gross_profit_to_date': C.dec(gp),
            'estimated_gross_profit': C.dec(report['estimated_gross_profit']),
            # Margin is a share of the contract; without one it is not a number.
            'margin_pct': (str(round(float(gp) / float(cv) * 100, 2))
                           if gp is not None and cv and float(cv) else None),
        })
    with_contract = [r for r in rows if r['contract_value'] is not None]
    total_cv = sum(float(r['contract_value']) for r in with_contract)
    total_gp = sum(float(r['gross_profit_to_date']) for r in with_contract
                   if r['gross_profit_to_date'] is not None)
    return {
        'columns': cols, 'rows': rows,
        'summary': {
            'projects': len(rows), 'projects_without_contract': no_contract,
            'contract_value': str(round(total_cv, 3)) if with_contract else None,
            'gross_profit_to_date': str(round(total_gp, 3)) if with_contract else None,
            'margin_pct': str(round(total_gp / total_cv * 100, 2)) if total_cv else None,
            'loss_making': sum(1 for r in with_contract
                               if r['gross_profit_to_date'] is not None
                               and float(r['gross_profit_to_date']) < 0),
        },
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref,
                 'title': 'Profitability Analysis'},
    }
