"""
Phase 9 · Part 4 — Executive category providers.

Health/summary reports for the top of the hierarchy. They read the same
``DashboardKPISnapshot`` rows the Phase-8 cockpit serves, so the numbers are
identical to the dashboards (single source of truth). ``project_health`` lives in
``demo.py`` (Part 1) — these add the portfolio/program/snapshot/strategic views.
"""

from ...models import ProjectStrategicAlignment
from ..report_registry import register
from . import _common as C

_COMPANY = {'type': 'string', 'required': True, 'label': 'Company'}
_SCOPE = {'type': 'string', 'required': True, 'label': 'Scope ref'}


def _kpi_columns():
    return [
        {'key': 'section', 'label': 'Section', 'type': 'string'},
        {'key': 'metric', 'label': 'Metric', 'type': 'string'},
        {'key': 'value', 'label': 'Value', 'type': 'string'},
    ]


def _flatten_snapshot(snap, scope_level, scope_ref):
    rows = []
    for section, metrics in (snap.kpis or {}).items():
        if not isinstance(metrics, dict):
            continue
        for metric, value in metrics.items():
            if isinstance(value, (list, dict)):
                continue
            rows.append({'section': section, 'metric': metric, 'value': value})
    return {
        'columns': _kpi_columns(), 'rows': rows,
        'summary': {'health': snap.health, 'health_breakdown': snap.health_breakdown,
                    'as_of_date': C.isodate(snap.as_of_date)},
        'meta': {'scope_level': scope_level, 'scope_ref': scope_ref,
                 'computed_at': snap.computed_at.isoformat() if snap.computed_at else None,
                 'source_versions': snap.source_versions},
    }


@register('portfolio_health', 'Portfolio Health Report', 'executive',
          description="Rolled-up KPI bundle + composite health for a portfolio.",
          params_schema={'company_id': _COMPANY, 'scope_ref': dict(_SCOPE, label='Portfolio id')},
          required_permission='pf-dashboard.view')
def portfolio_health(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('portfolio', scope_ref, user_companies)
    if not snap:
        return C.empty(_kpi_columns(), 'No portfolio snapshot — refresh first.',
                       scope_level='portfolio', scope_ref=scope_ref)
    return _flatten_snapshot(snap, 'portfolio', scope_ref)


@register('program_summary', 'Program Summary', 'executive',
          description="Rolled-up KPI bundle + composite health for a program.",
          params_schema={'company_id': _COMPANY, 'scope_ref': dict(_SCOPE, label='Program id')},
          required_permission='pf-dashboard.view')
def program_summary(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('program', scope_ref, user_companies)
    if not snap:
        return C.empty(_kpi_columns(), 'No program snapshot — refresh first.',
                       scope_level='program', scope_ref=scope_ref)
    return _flatten_snapshot(snap, 'program', scope_ref)


@register('project_snapshot', 'Project Snapshot', 'executive',
          description="One-line health card for a project (composite + per-domain RAG).",
          params_schema={'company_id': _COMPANY, 'scope_ref': dict(_SCOPE, label='Project code')},
          required_permission='pf-dashboard.view')
def project_snapshot(params, user_companies, request):
    scope_ref = C.require(params, 'scope_ref')
    snap = C.latest_dashboard_snapshot('project', scope_ref, user_companies)
    cols = [
        {'key': 'domain', 'label': 'Domain', 'type': 'string'},
        {'key': 'rag', 'label': 'RAG', 'type': 'string'},
    ]
    if not snap:
        return C.empty(cols, 'No project snapshot — refresh first.',
                       scope_level='project', scope_ref=scope_ref)
    breakdown = snap.health_breakdown or {}
    rows = [{'domain': domain, 'rag': rag} for domain, rag in breakdown.items()]
    return {'columns': cols, 'rows': rows,
            'summary': {'composite_health': snap.health, 'as_of_date': C.isodate(snap.as_of_date)},
            'meta': {'scope_level': 'project', 'scope_ref': scope_ref}}


@register('strategic_alignment', 'Strategic Alignment Report', 'executive',
          description="Projects mapped to strategic goals with contribution weight.",
          params_schema={'company_id': _COMPANY,
                         'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'}},
          required_permission='planning-portfolio.view')
def strategic_alignment(params, user_companies, request):
    company_id = C.require(params, 'company_id')
    qs = (ProjectStrategicAlignment.objects
          .select_related('project', 'strategic_goal')
          .filter(strategic_goal__company_id=company_id))
    scope_ref = params.get('scope_ref')
    if scope_ref:
        qs = qs.filter(project__project_code=scope_ref)
    qs = qs.order_by('-contribution_weight')
    rows = [{
        'project_code': a.project.project_code,
        'project_name': a.project.project_name,
        'goal': a.strategic_goal.title,
        'contribution_weight': C.dec(a.contribution_weight),
    } for a in qs]
    return {
        'columns': [
            {'key': 'project_code', 'label': 'Project', 'type': 'string'},
            {'key': 'project_name', 'label': 'Name', 'type': 'string'},
            {'key': 'goal', 'label': 'Strategic Goal', 'type': 'string'},
            {'key': 'contribution_weight', 'label': 'Contribution', 'type': 'number'},
        ],
        'rows': rows,
        'summary': {'total': len(rows)},
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref},
    }


@register('executive_dashboard', 'Executive Dashboard', 'executive',
          description="Company-wide roll-up: one health line per portfolio, with totals.",
          params_schema={'company_id': _COMPANY},
          required_permission='pf-dashboard.view')
def executive_dashboard(params, user_companies, request):
    """
    The top of the hierarchy in one table: every portfolio the company holds,
    its composite health and the headline KPIs behind it.

    Reads the same ``DashboardKPISnapshot`` rows as ``portfolio_health`` -- this
    one just reads them across every portfolio instead of one, so the executive
    view and the per-portfolio report cannot disagree.
    """
    from ...models import Portfolio

    company_id = C.require(params, 'company_id')
    cols = [
        {'key': 'portfolio', 'label': 'Portfolio', 'type': 'string'},
        {'key': 'code', 'label': 'Code', 'type': 'string'},
        {'key': 'health', 'label': 'Health', 'type': 'string'},
        {'key': 'spi', 'label': 'SPI', 'type': 'string'},
        {'key': 'cpi', 'label': 'CPI', 'type': 'string'},
        {'key': 'on_time_pct', 'label': 'On time %', 'type': 'string'},
        {'key': 'on_budget_pct', 'label': 'On budget %', 'type': 'string'},
        {'key': 'open_risk_exposure', 'label': 'Risk exposure', 'type': 'string'},
        {'key': 'as_of_date', 'label': 'As of', 'type': 'date'},
    ]
    portfolios = list(Portfolio.objects.filter(company_id=company_id).order_by('name'))
    if not portfolios:
        return C.empty(cols, 'No portfolios for this company.', title='Executive Dashboard')

    rows, counts = [], {'green': 0, 'amber': 0, 'red': 0}
    unrated = 0
    for pf in portfolios:
        snap = C.latest_dashboard_snapshot('portfolio', str(pf.pk), user_companies)
        kpis = (snap.kpis or {}) if snap else {}
        portfolio_block = kpis.get('portfolio') or {}
        schedule_block = kpis.get('schedule') or {}
        cost_block = kpis.get('cost') or {}
        risk_block = kpis.get('risk') or {}
        if snap and snap.health in counts:
            counts[snap.health] += 1
        elif snap is None:
            unrated += 1
        rows.append({
            'portfolio': pf.name,
            'code': getattr(pf, 'code', None) or '',
            # "not computed" is not a health; a portfolio nobody has refreshed
            # must not be reported as green.
            'health': snap.health if snap else None,
            'spi': schedule_block.get('spi'),
            'cpi': cost_block.get('cpi'),
            'on_time_pct': portfolio_block.get('on_time_pct'),
            'on_budget_pct': portfolio_block.get('on_budget_pct'),
            'open_risk_exposure': risk_block.get('open_risk_exposure'),
            'as_of_date': C.isodate(snap.as_of_date) if snap else None,
        })
    return {'columns': cols, 'rows': rows,
            'summary': {'portfolio_count': len(portfolios),
                        'green': counts['green'], 'amber': counts['amber'], 'red': counts['red'],
                        'not_computed': unrated},
            'meta': {'title': 'Executive Dashboard', 'company_id': company_id}}
