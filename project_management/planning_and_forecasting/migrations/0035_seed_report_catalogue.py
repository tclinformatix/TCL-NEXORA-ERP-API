"""
Phase 9 · Part 6 — seed the full report catalogue.

Data migration: materialise every declared ``ReportDefinition`` (SDD §3).
Registry-backed reports are seeded ``is_active=True``; the remaining declared
reports are seeded ``is_active=False`` (providers land later). Idempotent, so it is
safe under re-run / --keepdb.
"""

from django.db import migrations


def seed_catalogue(apps, schema_editor):
    from project_management.planning_and_forecasting.report_feature.catalogue import (
        seed_full_catalogue,
    )
    ReportDefinition = apps.get_model('planning_and_forecasting', 'ReportDefinition')
    seed_full_catalogue(model=ReportDefinition)


def unseed_catalogue(apps, schema_editor):
    """Remove catalogue rows that carry no snapshots (best-effort reverse)."""
    from project_management.planning_and_forecasting.report_feature import report_registry
    from project_management.planning_and_forecasting.report_feature.catalogue import PROVIDERLESS
    ReportDefinition = apps.get_model('planning_and_forecasting', 'ReportDefinition')
    codes = {s.code for s in report_registry.iter_specs()} | {c for c, _t, _cat in PROVIDERLESS}
    ReportDefinition.objects.filter(code__in=codes, snapshots__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('planning_and_forecasting', '0034_reportdefinition_reportschedule_reportsnapshot_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_catalogue, unseed_catalogue),
    ]
