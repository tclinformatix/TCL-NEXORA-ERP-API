"""
Wave 8 entry point — requisitions.

One pass: ``Erp.Requisition`` (+ its ``Erp.RequisitionItemDetail`` lines) →
``Requisition`` (+ ``RequisitionLineItem``). Lines are written as part of their
header, so there is no second migrator — see the module docstring on
``requisition_upsert_migrator`` for why.

Notifications are suppressed for the duration: 15,293 historical requisitions,
7,426 of them arriving already approved, would otherwise fire an approval
notification per layer per document at a live HRM instance.
"""
from ...base.mapping_store import MappingStore
from ...context import migration_mode
from ...employee_migrator.employee_resolver import EmployeeResolver
from .requisition_upsert_migrator import RequisitionUpsertMigrator

MODULE = 'requisition'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    migrator = RequisitionUpsertMigrator(
        cursor, config, resolver=resolver,
        run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size or 500, stdout=stdout, refresh=refresh,
    )

    with migration_mode():
        totals = dict(migrator.migrate())

    for key, value in migrator.line_stats.items():
        totals[f'line_items_{key}'] = value

    unresolved = resolver.unresolved
    if unresolved:
        write(f"  requisition actors that could not be resolved: "
              f"{dict(list(unresolved.items())[:10])}")
        totals['unresolved_actors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'project_migrator/requisition_migrator', 'requisition_mappings.json',
            ),
        )

    return totals
