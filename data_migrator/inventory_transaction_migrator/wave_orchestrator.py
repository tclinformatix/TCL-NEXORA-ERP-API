"""
Wave 11 entry point — inventory transactions.

Three passes, in this order and no other:

1. ``GoodsReceiptNote`` + line items — documents only, no stock.
2. ``MaterialIssue`` + line items — documents only, no stock.
3. ``StockReplay`` — one chronological pass over both, building the ledger,
   the warehouse balances and the cost layers.
4. ``FulfilmentWriteBack`` — rolls the receipts and issues up onto the purchase
   order and requisition lines they fulfil, which waves 10 and 8 left at zero
   because no receipt existed when they ran.

The split exists because a receipt and an issue have to be applied in date
order across *both* tables: the weighted-average cost an issue is priced at is
whatever the receipts before it left in the bucket. Posting each migrator's
movements as it went would price every issue against the whole receipt history.

Two source pairs originally scoped to this wave are **not** here.
``Erp.StockAdjust`` (2 rows) and ``Erp.OrderDeliver`` (3 rows) are abandoned
test records — no warehouse, phantom products, `test` in the remarks — and are
skipped by decision. The evidence is in
``migration_plans/14_WAVE11_INVENTORY_TRANSACTIONS.md`` §1.

Notifications stay suppressed throughout, and **no journal is posted**: wave 6
owns the general ledger and already carries every one of these transactions.
"""
from ..base.mapping_store import MappingStore
from ..context import migration_mode
from ..employee_migrator.employee_resolver import EmployeeResolver
from .fulfilment_writeback import FulfilmentWriteBack
from .grn_upsert_migrator import GRNUpsertMigrator
from .issue_upsert_migrator import MaterialIssueUpsertMigrator
from .stock_replay import StockReplay

MODULE = 'inventory_transactions'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    common = dict(
        run=run, dry_run=dry_run, store=store, limit=limit,
        batch_size=batch_size or 250, stdout=stdout, refresh=refresh,
    )

    totals = {}
    with migration_mode():
        receipts = GRNUpsertMigrator(cursor, config, resolver=resolver, **common)
        totals.update(receipts.migrate())
        for key, value in receipts.line_stats.items():
            totals[f'grn_lines_{key}'] = value

        issues = MaterialIssueUpsertMigrator(
            cursor, config, resolver=resolver, **common)
        for key, value in issues.migrate().items():
            totals[f'issues_{key}'] = value
        for key, value in issues.line_stats.items():
            totals[f'issue_lines_{key}'] = value

        replay = StockReplay(
            config, run=run, dry_run=dry_run, stdout=stdout,
            batch_size=common['batch_size'],
            planned=receipts.planned_movements + issues.planned_movements)
        for key, value in replay.replay().items():
            totals[f'stock_{key}'] = value

        # Tell waves 8 and 10 what was received and issued. Runs last: it reads
        # the documents this wave has just finished writing.
        writeback = FulfilmentWriteBack(run=run, dry_run=dry_run, stdout=stdout)
        for key, value in writeback.apply().items():
            totals[f'fulfilment_{key}'] = value

    unresolved = resolver.unresolved
    if unresolved:
        write(f"  inventory actors that could not be resolved: "
              f"{dict(list(unresolved.items())[:10])}")
        totals['unresolved_actors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'inventory_transaction_migrator',
                'inventory_transaction_mappings.json',
            ),
        )

    return totals
