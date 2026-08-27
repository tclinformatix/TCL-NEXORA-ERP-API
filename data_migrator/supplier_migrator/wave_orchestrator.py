"""
Wave 4 entry point — supplier master.

Order is forced by the foreign keys:

  1. VendorType          (Erp.VendorType, 3 rows — a global lookup)
  2. Vendor              (Erp.Vendor, 333 rows, needs its type and wave 1's accounts)
  3. TermsandConditions  (POTremsAndCondition, 13 rows, links back to vendors)

All three share one ``MappingStore`` so the vendor pass can resolve the types
and the terms pass can resolve the vendors.
"""
from ..base.mapping_store import MappingStore
from ..employee_migrator.employee_resolver import EmployeeResolver
from .terms_upsert_migrator import TermsUpsertMigrator
from .vendor_type_upsert_migrator import VendorTypeUpsertMigrator
from .vendor_upsert_migrator import VendorUpsertMigrator

MODULE = 'supplier'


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

    absorb(VendorTypeUpsertMigrator(cursor, config, **common).migrate())
    absorb(VendorUpsertMigrator(cursor, config, **common).migrate())
    absorb(TermsUpsertMigrator(cursor, config, resolver=resolver, **common).migrate())

    unresolved = resolver.unresolved
    if unresolved:
        (stdout.write if stdout else print)(
            f"  T&C authors that could not be resolved: {dict(list(unresolved.items())[:10])}"
        )
        totals['unresolved_authors'] = len(unresolved)

    if not dry_run:
        store.export_json(
            config.module_artifact_path('supplier_migrator', 'supplier_mappings.json'),
        )

    return totals
