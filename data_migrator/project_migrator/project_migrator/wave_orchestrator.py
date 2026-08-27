"""
Wave 2 entry point — the organisational spine.

Order is forced by the foreign keys:

  1. ProjectType + CostCenterType   (Accounting_CostCenterType, 22 rows)
  2. Project                        (Accounting_CostCenter, 63 rows)
  3. CostCenter                     (same source, needs its Project)
  4. ProjectWorks                   (Erp.OrderMaster, 191 rows, needs Projects)
  5. Warehouse                      (Erp.StockInfo, 10 rows, name-matched to CostCenters)

All five share one ``MappingStore`` so later passes can resolve earlier ones.

Step 2 is followed by a location backfill. Nexora scopes every list by
``project_location__in=<user's locations>`` and SQL ``IN`` never matches NULL,
so a project without a location is invisible to everyone — including a
superuser. KGeCom has no location to migrate, so the company default is used.
"""
from ...base.mapping_store import MappingStore
from ...employee_migrator.employee_resolver import EmployeeResolver
from ...inventory_migrator.warehouse_upsert_migrator import WarehouseUpsertMigrator
from .center_upsert_migrators import (
    CostCenterUpsertMigrator,
    ProjectUpsertMigrator,
    backfill_project_locations,
)
from .project_works_upsert_migrator import ProjectWorksUpsertMigrator
from .type_upsert_migrators import (
    CostCenterTypeUpsertMigrator,
    ProjectTypeUpsertMigrator,
)

MODULE = 'project_cost_center'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)

    common = dict(
        run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size, stdout=stdout, refresh=refresh,
    )

    totals = {
        'source_rows': 0, 'created': 0, 'updated': 0,
        'unchanged': 0, 'skipped': 0, 'failed': 0,
    }

    def absorb(stats):
        for key, value in (stats or {}).items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value

    absorb(ProjectTypeUpsertMigrator(cursor, config, **common).migrate())
    absorb(CostCenterTypeUpsertMigrator(cursor, config, **common).migrate())
    absorb(ProjectUpsertMigrator(cursor, config, resolver=resolver, **common).migrate())
    # Projects created before the migrator set a location are still null, and a
    # null location hides them from every list in the application.
    absorb(backfill_project_locations(config, dry_run=dry_run, stdout=stdout))
    absorb(CostCenterUpsertMigrator(cursor, config, resolver=resolver, **common).migrate())
    absorb(ProjectWorksUpsertMigrator(cursor, config, **common).migrate())
    absorb(WarehouseUpsertMigrator(cursor, config, **common).migrate())

    unresolved = resolver.unresolved
    if unresolved:
        (stdout.write if stdout else print)(
            f"  managers that could not be resolved: {dict(list(unresolved.items())[:10])}"
        )
        totals['unresolved_managers'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path('project_migrator', 'project_mappings.json'),
        )

    return totals
