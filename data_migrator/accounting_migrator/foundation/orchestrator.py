"""
Wave 1 entry point — accounting foundation.

Order matters and is not negotiable:

  1. currency, accounting config, fiscal calendar  (nothing can be saved without them)
  2. chart of accounts                              (needs the config for code generation)
  3. journals                                       (need a currency)
"""
from ...base.mapping_store import MappingStore
from ..coa_migrator.coa_upsert_migrator import COAUpsertMigrator
from ..journal_migrator.journal_upsert_migrator import JournalUpsertMigrator
from .accounting_foundation import AccountingFoundation

MODULE = 'accounting_foundation'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)

    totals = {
        'source_rows': 0, 'created': 0, 'updated': 0,
        'unchanged': 0, 'skipped': 0, 'failed': 0,
    }

    def absorb(stats):
        for key, value in (stats or {}).items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value

    # 1 — settings the ORM refuses to save without.
    #
    # Its counts are kept in their own keys rather than folded into
    # created/updated: currencies, config, fiscal years and periods are not
    # rows of any source table, so adding them to `created` while `source_rows`
    # counts only migrated rows makes the reconciliation check report a
    # negative discrepancy.
    foundation_stats = AccountingFoundation(
        cursor, config, run=run, dry_run=dry_run, stdout=stdout
    ).migrate()
    totals['fiscal_years'] = foundation_stats.get('fiscal_years', 0)
    totals['fiscal_periods'] = foundation_stats.get('fiscal_periods', 0)
    totals['settings_created'] = foundation_stats.get('created', 0)
    totals['settings_updated'] = foundation_stats.get('updated', 0)

    # 2 — chart of accounts
    absorb(COAUpsertMigrator(
        cursor, config, run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size, stdout=stdout, refresh=refresh,
    ).migrate())

    # 3 — journals
    absorb(JournalUpsertMigrator(
        cursor, config, run=run, dry_run=dry_run, store=store,
        limit=limit, batch_size=batch_size, stdout=stdout, refresh=refresh,
    ).migrate())

    if not dry_run:
        store.export_json(
            config.module_artifact_path('accounting_migrator', 'coa_mappings.json'),
            entities=('accounts', 'journals'),
        )

    return totals
