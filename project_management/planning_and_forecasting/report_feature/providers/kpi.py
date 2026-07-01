"""
Phase 9 · Part 6 — Executive-KPI category providers.

KPI dashboards flatten the canonical ``DashboardKPISnapshot`` bundle for a scope —
the very same materialised read model the Phase-8 cockpit serves, so executive KPIs
and the dashboard are identical by construction.
"""

from ..report_registry import register
from . import _common as C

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
