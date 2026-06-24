"""
Phase 9 · Part 6 — the full report catalogue (SDD §3, ~70 reports).

The code registry (``report_registry``) holds the reports that have a working
provider; this module adds the *remaining* declared reports as ``ReportDefinition``
rows with ``is_active=False`` so the catalogue is complete day one and the rest
light up as their providers land (just register a provider + flip ``is_active``).

``seed_full_catalogue`` is called by the Part-6 data migration (and is idempotent,
so it is safe to re-run).
"""

from . import report_registry, seeding

# Per-category default permission for the not-yet-implemented (providerless) reports.
_CATEGORY_PERMISSION = {
    'executive': 'pf-dashboard.view',
    'planning': 'planning-wbs.view',
    'progress': 'planning-wbs.view',
    'financial': 'budget-planning.view',
    'resource': 'resource-planning.view',
    'risk': 'risk-management.view',
    'quality': 'quality-planning.view',
    'forecast': 'schedule-forecast.view',
    'kpi': 'pf-dashboard.view',
}

# Declared-but-not-yet-implemented reports (code, title, category). Providers for
# these arrive incrementally; until then they are seeded is_active=False.
PROVIDERLESS = [
    # Executive
    ('executive_dashboard', 'Executive Dashboard', 'executive'),
    # Planning
    ('calendar_utilisation_report', 'Calendar Utilisation Report', 'planning'),
    # Progress
    ('daily_progress_report', 'Daily Progress Report', 'progress'),
    ('weekly_progress_report', 'Weekly Progress Report', 'progress'),
    ('monthly_progress_report', 'Monthly Progress Report', 'progress'),
    ('time_tracking_report', 'Time Tracking Report', 'progress'),
    ('timesheet_analysis', 'Timesheet Analysis', 'progress'),
    # Financial
    ('cpi_report', 'CPI Report', 'financial'),
    ('spi_report', 'SPI Report', 'financial'),
    ('eac_report', 'Estimate at Completion (EAC)', 'financial'),
    ('etc_report', 'Estimate to Complete (ETC)', 'financial'),
    ('vac_report', 'Variance at Completion (VAC)', 'financial'),
    ('procurement_cost_report', 'Procurement Cost Report', 'financial'),
    ('labor_cost_analysis', 'Labor Cost Analysis', 'financial'),
    ('profitability_analysis', 'Profitability Analysis', 'financial'),
    # Resource
    ('team_workload', 'Team Workload', 'resource'),
    ('department_workload', 'Department Workload', 'resource'),
    ('skill_utilisation', 'Skill Utilisation', 'resource'),
    ('equipment_utilisation', 'Equipment Utilisation', 'resource'),
    ('asset_usage', 'Asset Usage', 'resource'),
    # Risk
    ('risk_trend', 'Risk Trend', 'risk'),
    # Quality
    ('qa_dashboard', 'QA Dashboard', 'quality'),
    ('qc_dashboard', 'QC Dashboard', 'quality'),
    # Forecast
    ('resource_forecast', 'Resource Forecast', 'forecast'),
    ('cashflow_forecast', 'Cash Flow Forecast', 'forecast'),
    ('schedule_variance_forecast', 'Schedule Variance Forecast', 'forecast'),
    ('productivity_forecast', 'Productivity Forecast', 'forecast'),
    # Executive KPI
    ('department_kpi_dashboard', 'Department KPI Dashboard', 'kpi'),
    ('team_kpi_dashboard', 'Team KPI Dashboard', 'kpi'),
    ('individual_kpi_dashboard', 'Individual KPI Dashboard', 'kpi'),
    ('sla_dashboard', 'SLA Dashboard', 'kpi'),
    ('productivity_dashboard', 'Productivity Dashboard', 'kpi'),
    ('efficiency_dashboard', 'Efficiency Dashboard', 'kpi'),
]

_DEFAULT_PARAMS = {'company_id': {'type': 'string', 'required': True, 'label': 'Company'},
                   'scope_ref': {'type': 'string', 'required': False, 'label': 'Scope ref'}}


def seed_full_catalogue(model=None):
    """
    Seed the complete catalogue: registry-backed reports active, the rest inactive.
    Pass a historical ``ReportDefinition`` (``apps.get_model``) from a migration.
    Returns (active_count, providerless_count). Idempotent.
    """
    from ..models import ReportDefinition
    Definition = model or ReportDefinition

    active = seeding.sync_report_definitions(activate=True, model=Definition)
    active_codes = {d.code for d in active}

    placed = 0
    for code, title, category in PROVIDERLESS:
        if code in active_codes:
            continue  # a provider exists → already seeded active
        Definition.objects.update_or_create(
            code=code,
            defaults={
                'title': title, 'category': category,
                'description': f"{title} (catalogue entry — provider pending).",
                'params_schema': _DEFAULT_PARAMS, 'data_service': None,
                'output_formats': ['json', 'csv', 'xlsx', 'pdf'],
                'required_permission': _CATEGORY_PERMISSION.get(category),
                'is_active': False, 'is_scheduleable': True,
            },
        )
        placed += 1
    return len(active), placed


def catalogue_size():
    """Total declared reports = registered providers + providerless placeholders."""
    return len(report_registry.iter_specs()) + len(PROVIDERLESS)
