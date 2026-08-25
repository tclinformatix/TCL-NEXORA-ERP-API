"""
Wave 6 entry point — the general ledger.

One pass: ``dbo.Voucher`` (+ its ``VoucherDetail`` lines) → ``JournalEntry``
(+ ``JournalLine``). Lines are written as part of their entry, so there is no
second migrator.

Notifications are suppressed for the duration: nothing about replaying 7,560
historical vouchers should reach a live HRM instance.
"""
from ...base.mapping_store import MappingStore
from ...context import migration_mode
from ...employee_migrator.employee_resolver import EmployeeResolver
from .voucher_upsert_migrator import VoucherUpsertMigrator

MODULE = 'journal'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)

    migrator = VoucherUpsertMigrator(
        cursor, config, resolver=resolver,
        run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size or 250, stdout=stdout, refresh=refresh,
    )

    with migration_mode():
        totals = dict(migrator.migrate())

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'accounting_migrator/voucher_migrator', 'voucher_mappings.json',
            ),
        )

    return totals
