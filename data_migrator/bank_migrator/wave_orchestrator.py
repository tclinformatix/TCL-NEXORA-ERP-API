"""
Wave 5 entry point — banks, bank accounts, cheque books and cheques.

Order is forced by the foreign keys:

  0. Foundation       GL accounts for the 6 untagged bank accounts, plus the
                      supplier sub-ledger policies (see bank_foundation.py)
  1. Bank             (dbo.Bank, 26 rows)
  2. BankBranch       (dbo.BankBranch, 33 rows)
  3. BankAccount      (same source — the old table holds both)
  4. ChequeBook       (Erp.ChequeBook, 137 rows) + ~6,180 ChequeLeaf pages
  5. Cheque           (Erp.ChequeRegister, 2,522 rows)

All passes share one ``MappingStore`` so each can resolve the ones before it.
"""
from ..base.mapping_store import MappingStore
from ..employee_migrator.employee_resolver import EmployeeResolver
from .bank_account_upsert_migrators import (
    BankAccountUpsertMigrator,
    BankBranchUpsertMigrator,
)
from .bank_foundation import BankFoundation
from .bank_upsert_migrator import BankUpsertMigrator
from .cheque_book_upsert_migrator import ChequeBookUpsertMigrator
from .cheque_upsert_migrator import ChequeUpsertMigrator

MODULE = 'bank'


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

    # -- 0. foundation ------------------------------------------------------
    foundation = BankFoundation(
        cursor, config, store=store, dry_run=dry_run, stdout=stdout,
    )
    gl_accounts, foundation_stats = foundation.run()
    # Kept out of created/updated so the run still reconciles against
    # source_rows — these are target-side scaffolding, not migrated rows.
    totals.update(foundation_stats)

    # -- 1..5 ---------------------------------------------------------------
    absorb(BankUpsertMigrator(cursor, config, resolver=resolver, **common).migrate())
    absorb(BankBranchUpsertMigrator(cursor, config, **common).migrate())
    absorb(BankAccountUpsertMigrator(
        cursor, config, resolver=resolver, gl_accounts=gl_accounts, **common
    ).migrate())

    book_migrator = ChequeBookUpsertMigrator(cursor, config, **common)
    book_stats = book_migrator.migrate()
    leaves = book_stats.pop('cheque_leaves_created', 0)
    absorb(book_stats)
    totals['cheque_leaves_created'] = totals.get('cheque_leaves_created', 0) + leaves

    absorb(ChequeUpsertMigrator(cursor, config, **common).migrate())

    unresolved = resolver.unresolved
    if unresolved:
        (stdout.write if stdout else print)(
            f"  bank actors that could not be resolved: {dict(list(unresolved.items())[:10])}"
        )
        totals['unresolved_actors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path('bank_migrator', 'bank_mappings.json'),
        )

    return totals
