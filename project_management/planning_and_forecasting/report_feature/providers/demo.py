"""
Phase 9 · Part 1 — representative providers that exercise the runner end-to-end.

These are real, reusable providers (not throwaway): each reads an existing
materialised fact and reshapes it into the canonical report payload. They are
deliberately one-per-pattern so Part 1 proves the framework against both a
KPI-snapshot source and a row-listing source. Parts 4-6 add the full catalogue in
the per-category provider modules and may supersede/move these.

Single source of truth: ``project_health`` reads the same ``DashboardKPISnapshot``
the Phase-8 cockpit serves, so the report and the dashboard never disagree.
"""

from django.core.exceptions import ValidationError

from ...models import DashboardKPISnapshot, Risk, BudgetVariance, ProjectBudget
from ..report_registry import register


def _require(params, name):
    value = params.get(name)
    if not value:
        raise ValidationError(f"Parameter '{name}' is required.")
    return value


@register(
    'project_health', 'Project Health Report', 'executive',
    description="Latest dashboard KPI bundle (schedule/cost/risk/quality health) for a project.",
    params_schema={
        'company_id': {'type': 'string', 'required': True, 'label': 'Company'},
        'scope_ref': {'type': 'string', 'required': True, 'label': 'Project code'},
    },
    required_permission='pf-dashboard.view')
def project_health(params, user_companies, request):
    """Read the latest project ``DashboardKPISnapshot`` and flatten its bundle to rows."""
    scope_ref = _require(params, 'scope_ref')
    snap = (DashboardKPISnapshot.objects
            .filter(scope_level='project', scope_ref=scope_ref, company__in=user_companies)
            .order_by('-as_of_date', '-computed_at').first())
    if not snap:
        return {'columns': _kpi_columns(), 'rows': [],
                'summary': {'health': None, 'message': 'No dashboard snapshot — refresh first.'},
                'meta': {'scope_level': 'project', 'scope_ref': scope_ref}}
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
                    'as_of_date': snap.as_of_date.isoformat()},
        'meta': {'scope_level': 'project', 'scope_ref': scope_ref,
                 'computed_at': snap.computed_at.isoformat() if snap.computed_at else None,
                 'source_versions': snap.source_versions},
    }


def _kpi_columns():
    return [
        {'key': 'section', 'label': 'Section', 'type': 'string'},
        {'key': 'metric', 'label': 'Metric', 'type': 'string'},
        {'key': 'value', 'label': 'Value', 'type': 'string'},
    ]


@register(
    'risk_register', 'Risk Register', 'risk',
    description="Open/all risks for a project or company with score and priority.",
    params_schema={
        'company_id': {'type': 'string', 'required': True, 'label': 'Company'},
        'scope_ref': {'type': 'string', 'required': False, 'label': 'Project code'},
        'include': {'type': 'string', 'required': False, 'choices': ['open', 'all'],
                    'default': 'open', 'label': 'Include'},
    },
    required_permission='risk-management.view')
def risk_register(params, user_companies, request):
    """List ``Risk`` rows (the register), scoped by company (+optional project)."""
    company_id = _require(params, 'company_id')
    qs = Risk.objects.select_related('owner', 'category').filter(company_id=company_id)
    scope_ref = params.get('scope_ref')
    if scope_ref:
        qs = qs.filter(project__project_code=scope_ref)
    if (params.get('include') or 'open') != 'all':
        qs = qs.filter(status__in=('identified', 'assessed', 'planned', 'in_treatment', 'occurred'))
    qs = qs.order_by('-residual_score', '-inherent_score')

    rows = [{
        'risk_ref': r.risk_ref, 'title': r.title,
        'category': r.category.name if r.category_id else None,
        'probability': r.probability_level, 'impact_level': r.impact_level,
        'inherent_score': str(r.inherent_score) if r.inherent_score is not None else None,
        'residual_score': str(r.residual_score) if r.residual_score is not None else None,
        'priority': r.priority, 'status': r.status,
        'owner': r.owner.employee_full_name if r.owner_id else None,
    } for r in qs]
    by_priority = {}
    for r in rows:
        by_priority[r['priority']] = by_priority.get(r['priority'], 0) + 1
    return {
        'columns': [
            {'key': 'risk_ref', 'label': 'Ref', 'type': 'string'},
            {'key': 'title', 'label': 'Title', 'type': 'string'},
            {'key': 'category', 'label': 'Category', 'type': 'string'},
            {'key': 'probability', 'label': 'Probability', 'type': 'number'},
            {'key': 'impact_level', 'label': 'Impact', 'type': 'number'},
            {'key': 'inherent_score', 'label': 'Inherent', 'type': 'number'},
            {'key': 'residual_score', 'label': 'Residual', 'type': 'number'},
            {'key': 'priority', 'label': 'Priority', 'type': 'string'},
            {'key': 'status', 'label': 'Status', 'type': 'string'},
            {'key': 'owner', 'label': 'Owner', 'type': 'string'},
        ],
        'rows': rows,
        'summary': {'total': len(rows), 'by_priority': by_priority},
        'meta': {'company_id': str(company_id), 'scope_ref': scope_ref},
    }


@register(
    'budget_vs_actual', 'Budget vs Actual', 'financial',
    description="Planned vs committed vs actual variance per cost type for a project's budget.",
    params_schema={
        'company_id': {'type': 'string', 'required': True, 'label': 'Company'},
        'scope_ref': {'type': 'string', 'required': True, 'label': 'Project code'},
    },
    required_permission='budget-planning.view')
def budget_vs_actual(params, user_companies, request):
    """Read the latest ``BudgetVariance`` rows for a project's current/baseline budget version."""
    scope_ref = _require(params, 'scope_ref')
    budget = (ProjectBudget.objects.filter(project__project_code=scope_ref)
              .order_by('-created_at').first())
    if not budget:
        return {'columns': _bva_columns(), 'rows': [], 'summary': {},
                'meta': {'scope_ref': scope_ref, 'message': 'No budget for project.'}}
    version = (budget.versions.filter(is_baseline=True).first()
               or budget.versions.filter(is_current=True).first()
               or budget.versions.order_by('-version_no').first())
    if not version:
        return {'columns': _bva_columns(), 'rows': [], 'summary': {},
                'meta': {'scope_ref': scope_ref, 'message': 'No budget version.'}}
    latest = (BudgetVariance.objects.filter(version=version)
              .order_by('-as_of_date').values_list('as_of_date', flat=True).first())
    rows = []
    if latest:
        for v in BudgetVariance.objects.filter(version=version, as_of_date=latest).order_by('cost_type'):
            rows.append({
                'cost_type': v.cost_type or 'TOTAL',
                'planned': str(v.planned_base) if v.planned_base is not None else None,
                'committed': str(v.committed_base) if v.committed_base is not None else None,
                'actual': str(v.actual_base) if v.actual_base is not None else None,
                'variance': str(v.variance_base) if v.variance_base is not None else None,
                'variance_pct': str(v.variance_pct) if v.variance_pct is not None else None,
            })
    return {
        'columns': _bva_columns(), 'rows': rows,
        'summary': {'as_of_date': latest.isoformat() if latest else None,
                    'version_no': version.version_no},
        'meta': {'scope_ref': scope_ref, 'budget_id': str(budget.pk),
                 'version_id': str(version.pk)},
    }


def _bva_columns():
    return [
        {'key': 'cost_type', 'label': 'Cost Type', 'type': 'string'},
        {'key': 'planned', 'label': 'Planned', 'type': 'number'},
        {'key': 'committed', 'label': 'Committed', 'type': 'number'},
        {'key': 'actual', 'label': 'Actual', 'type': 'number'},
        {'key': 'variance', 'label': 'Variance', 'type': 'number'},
        {'key': 'variance_pct', 'label': 'Variance %', 'type': 'number'},
    ]
