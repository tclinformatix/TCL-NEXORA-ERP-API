"""
Wave 10 entry point — purchase orders.

Two passes, in this order and no other:

1. ``RequisitionRaisedForPO`` — one per requisition that produced an order.
   ``PurchaseOrder.requisition`` points at it, so it has to exist first.
2. ``PurchaseOrder`` + ``PurchaseOrderLineItems``, with the lines written as
   part of their header.

Both share one ``MappingStore`` because they are one module: pass 2 resolves a
raise through ``store.get('raises', ...)``, which is only populated because
pass 1 just wrote it.

Notifications stay suppressed throughout — 289 historical orders arriving
already approved would otherwise fire an approval notification each at a live
HRM instance.
"""
from ...base.mapping_store import MappingStore
from ...context import migration_mode
from ...employee_migrator.employee_resolver import EmployeeResolver
from .purchase_order_upsert_migrator import PurchaseOrderUpsertMigrator
from .raise_upsert_migrator import RaiseUpsertMigrator

MODULE = 'purchase_order'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    common = dict(
        run=run, dry_run=dry_run, store=store, limit=limit,
        batch_size=batch_size or 100, stdout=stdout, refresh=refresh,
    )

    totals = {}
    with migration_mode():
        raises = RaiseUpsertMigrator(cursor, config, resolver=resolver, **common)
        for key, value in raises.migrate().items():
            totals[f'raises_{key}'] = value

        orders = PurchaseOrderUpsertMigrator(
            cursor, config, resolver=resolver, **common
        )
        totals.update(orders.migrate())

    for key, value in orders.line_stats.items():
        totals[f'line_items_{key}'] = value

    unresolved = resolver.unresolved
    if unresolved:
        write(f"  purchase-order actors that could not be resolved: "
              f"{dict(list(unresolved.items())[:10])}")
        totals['unresolved_actors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'procurement_migrator/purchase_order_migrator',
                'purchase_order_mappings.json',
            ),
        )

    return totals
