"""
Wave 3 entry point — inventory masters.

Order is forced by the foreign keys:

  1. UnitOfMeasure    (Erp.Unit, 92 rows)
  2. ItemCategory     (Erp.ProductCategory, 58 rows — GL-wired to wave 1 accounts)
  3. ItemSubCategory  (Erp.ProductSubCategory, 285 rows, needs its category)
  4. Item             (Erp.Product, 2013 rows, needs a sub-category and a unit)
"""
from ..base.mapping_store import MappingStore
from .category_upsert_migrators import (
    ItemCategoryUpsertMigrator,
    ItemSubCategoryUpsertMigrator,
)
from .item_upsert_migrator import ItemUpsertMigrator
from .uom_upsert_migrator import UoMUpsertMigrator

MODULE = 'inventory_master'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)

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

    absorb(UoMUpsertMigrator(cursor, config, **common).migrate())
    absorb(ItemCategoryUpsertMigrator(cursor, config, **common).migrate())
    absorb(ItemSubCategoryUpsertMigrator(cursor, config, **common).migrate())
    absorb(ItemUpsertMigrator(cursor, config, **common).migrate())

    if not dry_run:
        store.export_json(
            config.module_artifact_path('inventory_migrator', 'inventory_mappings.json'),
        )

    return totals
