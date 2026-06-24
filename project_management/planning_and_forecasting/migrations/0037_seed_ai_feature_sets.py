"""
Phase 10 · Chunk 2 — seed default AI ``FeatureSet`` definitions.

Data migration: upsert one project-scope ``FeatureSet`` per prediction target
(declarative ``feature_schema`` from ``ai_feature.seeding.FEATURE_SCHEMAS``).
Features are auto-collected from already-materialised module facts; nothing is
entered by a user. Idempotent on ``code`` — safe under re-run / --keepdb.
"""

from django.db import migrations


def seed_feature_sets(apps, schema_editor):
    from project_management.planning_and_forecasting.ai_feature.seeding import sync_feature_sets
    FeatureSet = apps.get_model('planning_and_forecasting', 'FeatureSet')
    sync_feature_sets(model=FeatureSet)


def unseed_feature_sets(apps, schema_editor):
    """Remove seeded feature sets that have no vectors (best-effort reverse)."""
    from project_management.planning_and_forecasting.ai_feature.seeding import (
        FEATURE_SCHEMAS, feature_set_code,
    )
    FeatureSet = apps.get_model('planning_and_forecasting', 'FeatureSet')
    codes = [feature_set_code(t, 'project') for t in FEATURE_SCHEMAS]
    FeatureSet.objects.filter(code__in=codes, vectors__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('planning_and_forecasting', '0036_featureset_featurevector_forecastmodelregistry_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_feature_sets, unseed_feature_sets),
    ]
