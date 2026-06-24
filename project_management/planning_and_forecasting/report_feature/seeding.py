"""
Phase 9 — seed/sync ``ReportDefinition`` DB rows from the code registry.

The registry (``report_registry``) is the source of truth for *which* reports
exist and their catalogue metadata; this helper materialises those specs into
``ReportDefinition`` rows so the generic endpoints (catalogue/schema/run) can
resolve them. ``ReportDefinition`` rows for codes with no registered provider yet
are left ``is_active=False`` (Part 6 seeds the full ~70-row catalogue this way).

Idempotent: re-running updates metadata in place (keyed on ``code``). Used by
tests in Part 1 and by the Part 6 data migration.
"""

from ..models import ReportDefinition
from . import report_registry


def sync_report_definitions(codes=None, *, activate=True, model=None):
    """
    Upsert ``ReportDefinition`` rows from registered specs.

    ``codes`` limits the sync to a subset (default: all registered). ``activate``
    sets ``is_active`` for synced rows. ``model`` lets a data migration pass its
    historical ``apps.get_model`` class instead of the live import.
    """
    Definition = model or ReportDefinition
    synced = []
    for spec in report_registry.iter_specs():
        if codes is not None and spec.code not in codes:
            continue
        obj, _created = Definition.objects.update_or_create(
            code=spec.code,
            defaults={
                'title': spec.title,
                'category': spec.category,
                'description': spec.description,
                'params_schema': spec.params_schema,
                'data_service': f"report_registry:{spec.code}",
                'output_formats': list(spec.output_formats),
                'required_permission': spec.required_permission,
                'is_active': activate,
                'is_scheduleable': spec.is_scheduleable,
            },
        )
        synced.append(obj)
    return synced
