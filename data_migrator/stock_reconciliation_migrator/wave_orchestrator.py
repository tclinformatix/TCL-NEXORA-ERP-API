"""
Wave 14 entry point — stock reconciliation and period close.

Three parts, and the order is not arbitrary:

1. ``StockVerification`` — the position, and whether every balance still agrees
   with its own ledger rows. Runs always.
2. ``PhysicalCountImporter`` — a stocktake, if one was supplied, posted as a
   COUNT_VARIANCE adjustment through Nexora's own service.
3. ``FiscalPeriodCloser`` — closes every period ending before the cutover month.

The adjustment must post **before** the periods close, because Nexora resolves a
journal's period with ``status='OPEN'`` and fails when there is none. Closing
first would make the count unbookable.

    manage.py migrate_kgecom --module stock_reconciliation \\
        --count-file counts/central-store.csv --cutover-date 2026-08-31

Both arguments are optional and independent. With neither, the wave reports the
stock position and changes nothing — which is the expected state until the
client hands over a stocktake, because **KGeCom holds no physical count**: its
RM Stock Report is computed from the same receipts and issues wave 11 already
migrated. See ``migration_plans/17_WAVE14_STOCK_RECONCILIATION.md`` §1.
"""
from datetime import datetime

from ..context import migration_mode
from ..employee_migrator.employee_resolver import EmployeeResolver
from .period_closer import FiscalPeriodCloser
from .physical_count_importer import CountFileError, PhysicalCountImporter
from .stock_verification import StockVerification

MODULE = 'stock_reconciliation'


def _as_date(value):
    if value in (None, ''):
        return None
    if hasattr(value, 'year'):
        return value
    try:
        return datetime.strptime(str(value).strip(), '%Y-%m-%d').date()
    except ValueError as exc:
        raise CountFileError(
            f'--cutover-date {value!r} is not a date in YYYY-MM-DD form') from exc


def run(connection, config, *, run=None, dry_run=False, stdout=None,
        count_file=None, cutover_date=None, **_options):
    cursor = connection.cursor()
    resolver = EmployeeResolver(cursor, config)
    write = stdout.write if stdout else print

    cutover = _as_date(cutover_date)
    totals = {}

    with migration_mode():
        verification = StockVerification(run=run, stdout=stdout)
        for key, value in verification.verify().items():
            totals[f'stock_{key}'] = value

        importer = PhysicalCountImporter(
            config, count_file=count_file, cutover_date=cutover,
            run=run, dry_run=dry_run, stdout=stdout, resolver=resolver)
        for key, value in importer.apply().items():
            totals[f'count_{key}'] = value

        # Last: closing a period stops anything else posting into it.
        closer = FiscalPeriodCloser(
            config, cutover_date=cutover, run=run, dry_run=dry_run, stdout=stdout)
        for key, value in closer.close().items():
            totals[f'period_{key}'] = value

    if count_file and not cutover:
        write('  a count file was given without --cutover-date; the count needs '
              'a date to book against, so nothing was posted')

    return totals
