"""
Phase 10 · Chunk 6 — register the AI report providers in the report catalogue.

Data migration: upsert the ``ai_predictions`` + ``ai_insights`` ReportDefinition
rows (active) from the registry so they appear in the Phase-9 catalogue and run
through the generic report endpoint. Reuses ``sync_report_definitions`` (idempotent).
"""

from django.db import migrations


def seed_ai_reports(apps, schema_editor):
    from project_management.planning_and_forecasting.report_feature.seeding import (
        sync_report_definitions,
    )
    ReportDefinition = apps.get_model('planning_and_forecasting', 'ReportDefinition')
    sync_report_definitions(codes=['ai_predictions', 'ai_insights'], activate=True,
                            model=ReportDefinition)


def unseed_ai_reports(apps, schema_editor):
    ReportDefinition = apps.get_model('planning_and_forecasting', 'ReportDefinition')
    ReportDefinition.objects.filter(
        code__in=['ai_predictions', 'ai_insights'], snapshots__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('planning_and_forecasting', '0038_seed_forecast_model_registry'),
    ]

    operations = [
        migrations.RunPython(seed_ai_reports, unseed_ai_reports),
    ]
