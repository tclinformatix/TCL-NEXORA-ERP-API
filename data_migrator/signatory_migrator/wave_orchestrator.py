"""
Wave 13 entry point — per-record signatory history.

Two passes, one per document type, both writing ``ERPSignatoryApproval``:
requisitions (208,716 rows) and BOQ lines (1,066).

**No signatory engine and no layers are created.** The standing instruction is
to leave the engine alone and record signatories per record, so ``layer`` is
null on every migrated row and ``ERPSignatoryEngine`` / ``ERPSignatoryLayer``
stay empty. See ``migration_plans/16_WAVE13_SIGNATORY_HISTORY.md`` decision 4.

The 21 ``ComparativeStatement`` rows are out of scope with wave 9, whose source
records were abandoned test data.

Notifications stay suppressed: writing an approval row must not tell 102 people
that a 2024 requisition needs their signature.
"""
from ..base.mapping_store import MappingStore
from ..context import migration_mode
from ..employee_migrator.employee_resolver import EmployeeResolver
from .approval_upsert_migrator import (
    BOQLineApprovalMigrator, RequisitionApprovalMigrator)
from .employee_bridge import SignatoryEmployeeBridge

MODULE = 'signatory_history'


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        limit=None, batch_size=None, refresh=False, **_options):
    cursor = connection.cursor()
    store = MappingStore(MODULE, dry_run=dry_run)
    resolver = EmployeeResolver(cursor, config)
    bridge = SignatoryEmployeeBridge(resolver)
    write = stdout.write if stdout else print

    common = dict(
        run=run, dry_run=dry_run, store=store, bridge=bridge, limit=limit,
        batch_size=batch_size or 2000, stdout=stdout, refresh=refresh,
    )

    totals = {}
    with migration_mode():
        requisitions = RequisitionApprovalMigrator(cursor, config, **common)
        totals.update(requisitions.migrate())
        for status, count in sorted(requisitions.status_counts.items()):
            totals[f'req_{status.lower()}'] = count

        boq = BOQLineApprovalMigrator(cursor, config, **common)
        for key, value in boq.migrate().items():
            totals[f'boq_{key}'] = value
        for status, count in sorted(boq.status_counts.items()):
            totals[f'boq_{status.lower()}'] = count

    report = bridge.report()
    if report['unresolved_rows']:
        write(f"  signatories that could not be resolved: "
              f"{report['unresolved_rows']} rows, {report['unresolved_ids']} ids "
              f"{report['reasons']}")
        totals['unresolved_signatories'] = report['unresolved_rows']

    if not dry_run:
        store.export_json(
            config.module_artifact_path(
                'signatory_migrator', 'signatory_mappings.json'),
        )

    return totals
