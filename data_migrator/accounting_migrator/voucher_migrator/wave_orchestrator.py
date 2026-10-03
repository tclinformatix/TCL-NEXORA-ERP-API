"""
Wave 6 entry point — the general ledger.

One migrating pass: ``dbo.Voucher`` (+ its ``VoucherDetail`` lines) →
``JournalEntry`` (+ ``JournalLine``). Lines are written as part of their entry,
so there is no second migrator.

A second, target-side step follows it: ``seed_journal_sequences`` advances every
``JournalSequence`` past the vouchers just written, because the migrator creates
entries directly and never draws a number. See ``sequence_seeder`` for why that
is derived from the target rather than the source.

Between the two, ``renumber_native_vouchers`` moves vouchers raised in Nexora
itself (payroll accrual and disbursement) past any KGeCom number in the same
journal-month. KGeCom's own numbers are never touched. It has to run before the
sequences are seeded, so the next number Nexora issues follows the renumbered
vouchers.

Notifications are suppressed for the duration: nothing about replaying 7,560
historical vouchers should reach a live HRM instance.
"""
from ...base.mapping_store import MappingStore
from ...context import migration_mode
from ...employee_migrator.employee_resolver import EmployeeResolver
from .native_renumber import renumber_native_vouchers
from .sequence_seeder import seed_journal_sequences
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
        totals.update(renumber_native_vouchers(
            cursor, config, dry_run=dry_run, stdout=stdout,
            artifact_path=config.module_artifact_path(
                'accounting_migrator/voucher_migrator',
                'native_voucher_renumbering.json',
            ),
        ))
        totals.update(seed_journal_sequences(config, dry_run=dry_run, stdout=stdout))

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'accounting_migrator/voucher_migrator', 'voucher_mappings.json',
            ),
        )

    return totals
