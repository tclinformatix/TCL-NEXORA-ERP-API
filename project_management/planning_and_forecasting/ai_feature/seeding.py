"""
Phase 10 — declarative default ``FeatureSet`` definitions + seeding.

``FEATURE_SCHEMAS`` declares, per target, the features the FeatureBuilder collects
and the **source** each is read from (a dotted path into the auto-assembled fact
context — see ``feature_builder``). These are auto-collected from already-
materialised module facts; nothing here is entered by a user.

``sync_feature_sets`` upserts one default (project-scope) ``FeatureSet`` per target,
idempotent on ``code``. Reused by the seed data migration and by tests; the migration
passes ``model=apps.get_model(...)`` so it never imports the concrete model.
"""

# Per-target feature → source-path map. Paths resolve against the FeatureBuilder
# fact context: ``dashboard.<section>.<key>`` (Phase-8 bundle) | ``schedule_meta.*``
# | ``burn.*``. Missing inputs degrade gracefully (flagged in _coverage).
FEATURE_SCHEMAS = {
    'completion_date': {
        'spi': {'source': 'dashboard.schedule.spi', 'kind': 'float'},
        'sv_days': {'source': 'dashboard.schedule.sv_days', 'kind': 'int'},
        'pct_complete': {'source': 'dashboard.schedule.pct_complete_actual', 'kind': 'float'},
        'forecast_finish': {'source': 'dashboard.schedule.forecast_finish', 'kind': 'date'},
        'velocity': {'source': 'dashboard.schedule.velocity', 'kind': 'float'},
        'planned_start': {'source': 'schedule_meta.planned_start', 'kind': 'date'},
        'planned_end': {'source': 'schedule_meta.planned_end', 'kind': 'date'},
    },
    'overrun_prob': {
        'cpi': {'source': 'dashboard.cost.cpi', 'kind': 'float'},
        'bac': {'source': 'dashboard.cost.bac', 'kind': 'decimal'},
        'eac': {'source': 'dashboard.cost.eac', 'kind': 'decimal'},
        'vac': {'source': 'dashboard.cost.vac', 'kind': 'decimal'},
        'budget_vs_actual_pct': {'source': 'dashboard.cost.budget_vs_actual_pct', 'kind': 'float'},
        'contingency_used_pct': {'source': 'dashboard.cost.contingency_used_pct', 'kind': 'float'},
    },
    'resource_shortage': {
        'avg_utilisation': {'source': 'dashboard.resource.avg_utilisation', 'kind': 'float'},
        'overallocation_count': {'source': 'dashboard.resource.overallocation_count', 'kind': 'int'},
        'bench_pct': {'source': 'dashboard.resource.bench_pct', 'kind': 'float'},
        'capacity_vs_demand': {'source': 'dashboard.resource.capacity_vs_demand', 'kind': 'float'},
    },
    'procurement_delay': {
        'slip_days': {'source': 'dashboard.schedule.slip_days', 'kind': 'int'},
        'high_critical_count': {'source': 'dashboard.risk.high_critical_count', 'kind': 'int'},
        'open_issues': {'source': 'dashboard.risk.open_issues', 'kind': 'int'},
    },
    'cashflow': {
        'planned_inflow': {'source': 'dashboard.cash.planned_inflow', 'kind': 'decimal'},
        'planned_outflow': {'source': 'dashboard.cash.planned_outflow', 'kind': 'decimal'},
        'net': {'source': 'dashboard.cash.net', 'kind': 'decimal'},
        'cumulative': {'source': 'dashboard.cash.cumulative', 'kind': 'decimal'},
    },
    'risk_score': {
        'open_risk_exposure': {'source': 'dashboard.risk.open_risk_exposure', 'kind': 'float'},
        'high_critical_count': {'source': 'dashboard.risk.high_critical_count', 'kind': 'int'},
        'open_issues': {'source': 'dashboard.risk.open_issues', 'kind': 'int'},
    },
    'burn_rate': {
        'velocity': {'source': 'dashboard.schedule.velocity', 'kind': 'float'},
        'burn_velocity': {'source': 'burn.velocity', 'kind': 'float'},
        'pct_complete': {'source': 'dashboard.schedule.pct_complete_actual', 'kind': 'float'},
        'burn_rate_cost': {'source': 'dashboard.cost.burn_rate', 'kind': 'decimal'},
    },
    'defect_rate': {
        'open_defects': {'source': 'dashboard.quality.open_defects', 'kind': 'int'},
        'critical_defects': {'source': 'dashboard.quality.critical_defects', 'kind': 'int'},
        'first_pass_yield': {'source': 'dashboard.quality.first_pass_yield', 'kind': 'float'},
        'rework_pct': {'source': 'dashboard.quality.rework_pct', 'kind': 'float'},
    },
    'productivity': {
        'avg_utilisation': {'source': 'dashboard.resource.avg_utilisation', 'kind': 'float'},
        'velocity': {'source': 'dashboard.schedule.velocity', 'kind': 'float'},
        'pct_complete': {'source': 'dashboard.schedule.pct_complete_actual', 'kind': 'float'},
    },
}

TARGET_NAMES = {
    'completion_date': 'Completion Date',
    'overrun_prob': 'Budget-Overrun Probability',
    'resource_shortage': 'Resource Shortage',
    'procurement_delay': 'Procurement Delay',
    'cashflow': 'Cash-flow Projection',
    'risk_score': 'Risk Score',
    'burn_rate': 'Burn Rate',
    'defect_rate': 'Defect Rate',
    'productivity': 'Productivity',
}


def feature_set_code(target, scope_level='project'):
    return f"{target}_{scope_level}"


def sync_model_registry(model=None):
    """
    Seed one **active global-default** ``ForecastModelRegistry`` row per target,
    pointing at its built-in statistical strategy (``strategy_kind='statistical'``).
    Idempotent: if an active global row already exists for a target it is left alone.
    ``model`` lets the data migration pass the historical model. Returns the count
    of rows created.
    """
    from ..engine_core.forecasting.forecast_strategy import DEFAULT_STRATEGY_BY_TARGET
    if model is None:
        from ..models import ForecastModelRegistry as model

    created = 0
    for target, strategy_code in DEFAULT_STRATEGY_BY_TARGET.items():
        exists = model.objects.filter(
            target=target, company__isnull=True, is_active=True).exists()
        if exists:
            continue
        model.objects.create(
            target=target, company=None, strategy_code=strategy_code,
            strategy_kind='statistical', version='v1', is_active=True, params={})
        created += 1
    return created


def sync_feature_sets(targets=None, scope_level='project', model=None):
    """
    Upsert one default ``FeatureSet`` per target (idempotent on ``code``). ``model``
    lets the data migration pass the historical model via ``apps.get_model``.
    Returns the number of feature sets touched.
    """
    if model is None:
        from ..models import FeatureSet as model

    targets = targets or list(FEATURE_SCHEMAS.keys())
    touched = 0
    for target in targets:
        schema = FEATURE_SCHEMAS.get(target, {})
        model.objects.update_or_create(
            code=feature_set_code(target, scope_level),
            defaults={
                'name': f"{TARGET_NAMES.get(target, target)} ({scope_level})",
                'target': target,
                'scope_level': scope_level,
                'feature_schema': schema,
                'is_active': True,
            },
        )
        touched += 1
    return touched
