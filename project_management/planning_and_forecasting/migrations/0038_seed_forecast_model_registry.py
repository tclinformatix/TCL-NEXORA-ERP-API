"""
Phase 10 · Chunk 3 — seed default ForecastModelRegistry rows.

Data migration: one active **global-default** registry row per target, pointing at
its built-in statistical strategy. This is the v1 active strategy set; switching a
target to ML later is just inserting a new active ``ml:<name>`` row (no schema
change, SDD §12). Idempotent — leaves an existing active global row untouched.
"""

from django.db import migrations


def seed_registry(apps, schema_editor):
    from project_management.planning_and_forecasting.ai_feature.seeding import sync_model_registry
    ForecastModelRegistry = apps.get_model('planning_and_forecasting', 'ForecastModelRegistry')
    sync_model_registry(model=ForecastModelRegistry)


def unseed_registry(apps, schema_editor):
    """Remove the seeded statistical global-default rows (best-effort reverse)."""
    from project_management.planning_and_forecasting.engine_core.forecasting.forecast_strategy import (
        DEFAULT_STRATEGY_BY_TARGET,
    )
    ForecastModelRegistry = apps.get_model('planning_and_forecasting', 'ForecastModelRegistry')
    for target, strategy_code in DEFAULT_STRATEGY_BY_TARGET.items():
        ForecastModelRegistry.objects.filter(
            target=target, company__isnull=True, strategy_code=strategy_code,
            strategy_kind='statistical').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('planning_and_forecasting', '0037_seed_ai_feature_sets'),
    ]

    operations = [
        migrations.RunPython(seed_registry, unseed_registry),
    ]
