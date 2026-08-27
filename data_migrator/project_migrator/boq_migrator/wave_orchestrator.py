"""
Wave 7 entry point — BOQ and budgeting.

Order is forced by the foreign keys:

  1. BOQHeader          (Erp.OrderMaster, 191 — needs wave 2's ProjectWorks)
  2. BOQHeaderLineItem  (Erp.OrderDetail, 2,902 — needs its header and wave 3's units)
  3. Budgets            (Erp.FinishProductBOM, 4,570 across 738 BOQ lines —
                         needs the line items and wave 3's items)

All three share one ``MappingStore`` so pass 2 can resolve the headers pass 1
created and pass 3 can resolve the line items pass 2 created, within a single
run and without a round trip through the database for each lookup.

Notifications are suppressed for the duration: replaying historical BOQs should
not page anyone on a live HRM instance.
"""
from ...base.mapping_store import MappingStore
from ...context import migration_mode
from ...employee_migrator.employee_resolver import EmployeeResolver
from .boq_header_upsert_migrator import BOQHeaderUpsertMigrator
from .boq_line_upsert_migrator import BOQLineItemUpsertMigrator
from .budget_upsert_migrator import BudgetUpsertMigrator

MODULE = 'boq'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    common = dict(
        run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size or 200, stdout=stdout, refresh=refresh,
    )

    totals = {
        'source_rows': 0, 'created': 0, 'updated': 0,
        'unchanged': 0, 'skipped': 0, 'failed': 0,
    }

    def absorb(stats):
        for key, value in (stats or {}).items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value

    with migration_mode():
        absorb(BOQHeaderUpsertMigrator(cursor, config, **common).migrate())
        absorb(BOQLineItemUpsertMigrator(cursor, config, **common).migrate())

        budgets = BudgetUpsertMigrator(cursor, config, resolver=resolver, **common)
        absorb(budgets.migrate())

    for key, value in budgets.line_stats.items():
        totals[f'budget_lines_{key}'] = value

    unresolved = resolver.unresolved
    if unresolved:
        write(f"  BOM authors that could not be resolved: "
              f"{dict(list(unresolved.items())[:10])}")
        totals['unresolved_authors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'project_migrator/boq_migrator', 'boq_mappings.json',
            ),
        )

    return totals
