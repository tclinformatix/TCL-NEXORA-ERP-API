"""Entry point for the ``employee_backfill`` module."""
from .hrm_backfill import HRMBackfill


def run(connection, config, *, run=None, dry_run=False, stdout=None, **_options):
    """
    Signature shared by every module registered in ``data_migrator.registry``.

    Extra options the runner passes (``limit``, ``batch_size``, ``since``) do
    not apply here — the scan is a fixed sweep of distinct actor values, not a
    row-by-row migration — so they are accepted and ignored.
    """
    cursor = connection.cursor()
    backfill = HRMBackfill(cursor, config, run=run, dry_run=dry_run, stdout=stdout)
    return backfill.migrate()
