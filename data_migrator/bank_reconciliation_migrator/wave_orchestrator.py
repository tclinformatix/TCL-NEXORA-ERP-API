"""
Wave 12 entry point — bank reconciliation.

One pass. ``dbo.BankReconciliation`` is a flat table of ticks: one flag per
voucher line saying the bank cleared it on a given date. There is no header to
migrate first and no child rows to migrate after.

The ``Reconciliation`` headers are not migrated either — they are opened by
``ReconciliationService`` as the ticks are attached, one per bank account, which
is what the service does for a human ticking the same lines by hand. Nothing is
closed: KGeCom never closed a reconciliation period, and closing one here would
write a ``statement_balance`` of zero that reads as a real reconciled figure.

No journal is posted and no bank transaction is created. A reconciliation
records that money already in the ledger has cleared the bank; it moves nothing.
"""
from ..base.mapping_store import MappingStore
from ..context import migration_mode
from ..employee_migrator.employee_resolver import EmployeeResolver
from .reconciled_line_upsert_migrator import ReconciledLineUpsertMigrator

MODULE = 'bank_reconciliation'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    totals = {}
    with migration_mode():
        ticks = ReconciledLineUpsertMigrator(
            cursor, config, resolver=resolver,
            run=run, dry_run=dry_run, store=store, limit=limit,
            batch_size=batch_size or 250, stdout=stdout, refresh=refresh,
        )
        totals.update(ticks.migrate())
        for key, value in ticks.header_stats.items():
            totals[f'recon_{key}'] = value

    unresolved = resolver.unresolved
    if unresolved:
        write(f"  reconcilers that could not be resolved: "
              f"{dict(list(unresolved.items())[:10])}")
        totals['unresolved_actors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'bank_reconciliation_migrator',
                'bank_reconciliation_mappings.json',
            ),
        )

    return totals
