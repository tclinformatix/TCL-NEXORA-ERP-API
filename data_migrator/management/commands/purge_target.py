"""
Empty the target database of business data so the migration can re-seed it.

The target (``NEXORA_ERP_TRUE_TEST``) contains hand-made dev/seed records — 70
accounts, 329 journal lines, 93 items, 37 requisitions, 27 GRNs and so on.
Migrating on top of them would permanently mix invented test data with the real
history from KGeCom, so they are removed first.

This is irreversible. It requires ``--confirm <database name>`` typed exactly,
and refuses to run against a database whose name does not look like a test
target unless ``--allow-any-database`` is also passed.

What is PRESERVED:
  * ``snapshot_*``      — companies, employees, locations; owned by HRM, re-synced not re-created
  * ``auth_*`` / ``django_*`` / ``authentication_*`` — logins, content types, migration history
  * ``data_migrator_*`` — this tool's own tracking (mappings are cleared separately)
  * system seed data    — COA templates, report definitions, forecast registries, HRM task types

Everything else is business data and goes.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

#: Tables whose contents survive a purge.
PRESERVE_EXACT = {
    'authentication_erpusermodel',
    'sync_consumer_syncstate',
    'hrm_bridge_hrmtasktype',
    # COA templates and the report/forecast catalogues are shipped seed data,
    # not company records — re-creating them is not this migration's job.
    'accounting_accounttemplate',
    'accounting_templateaccount',
    'planning_and_forecasting_reportdefinition',
    'planning_and_forecasting_featureset',
    'planning_and_forecasting_forecastmodelregistry',
}

PRESERVE_PREFIXES = (
    'snapshot_',
    'auth_',
    'django_',
    'data_migrator_',
    'silk_',
)

#: Log tables — emptied only with --include-logs.
LOG_TABLES = {
    'audit_crudlog',
    'audit_syncauditlog',
    'procurement_procurementtransactionlog',
    'system_manager_emaillog',
    'bulk_operations_bulkuploadjob',
    'bulk_operations_bulkuploadjobrow',
}

TEST_DB_MARKERS = ('TEST', 'DEV', 'LOCAL', 'STAGING')


class Command(BaseCommand):
    help = "Delete business data from the migration target so it can be re-seeded from KGeCom"

    def add_arguments(self, parser):
        parser.add_argument('--confirm', default=None,
                            help="Type the target database name exactly to execute")
        parser.add_argument('--include-logs', action='store_true',
                            help="Also empty audit/transaction log tables")
        parser.add_argument('--clear-mappings', action='store_true',
                            help="Also clear data_migrator MigrationMap rows (do this with a full purge, "
                                 "or every module will think it has already migrated everything)")
        parser.add_argument('--allow-any-database', action='store_true',
                            help="Permit running against a database whose name has no TEST/DEV marker")

    # ------------------------------------------------------------------ entry

    def handle(self, *args, **options):
        db_name = connection.settings_dict['NAME']
        db_host = connection.settings_dict['HOST']

        targets = self._targets(options['include_logs'])
        populated = self._row_counts(targets)
        total_rows = sum(populated.values())

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"\nTarget database : {db_name} @ {db_host}"
        ))
        self.stdout.write(f"Tables with data: {len(populated)}   Rows: {total_rows}\n")

        for table, count in sorted(populated.items(), key=lambda kv: -kv[1]):
            self.stdout.write(f"  {table:<62} {count}")

        if not options['confirm']:
            self.stdout.write(self.style.WARNING(
                f"\nDRY RUN — nothing deleted.\n"
                f"To execute:  python manage.py purge_target --confirm {db_name}"
                f"{' --include-logs' if options['include_logs'] else ''} --clear-mappings"
            ))
            return

        if options['confirm'] != db_name:
            raise CommandError(
                f"--confirm must be exactly '{db_name}', got '{options['confirm']}'."
            )

        if not any(m in db_name.upper() for m in TEST_DB_MARKERS) \
                and not options['allow_any_database']:
            raise CommandError(
                f"'{db_name}' carries no TEST/DEV marker. If this really is the "
                "intended target, re-run with --allow-any-database."
            )

        if not populated:
            self.stdout.write(self.style.SUCCESS("Nothing to delete."))
            return

        self._truncate(sorted(populated))

        if options['clear_mappings']:
            self._clear_mappings()

        self.stdout.write(self.style.SUCCESS(
            f"\nPurged {total_rows} rows from {len(populated)} tables."
        ))
        self.stdout.write(
            "Next: python manage.py migrate_kgecom --module all --dry-run"
        )

    # -------------------------------------------------------------- internals

    def _all_tables(self):
        with connection.cursor() as cur:
            cur.execute("""
                SELECT tablename FROM pg_tables
                WHERE schemaname = 'public' ORDER BY tablename
            """)
            return [r[0] for r in cur.fetchall()]

    def _preserved(self, table, include_logs):
        if table in PRESERVE_EXACT:
            return True
        if table.startswith(PRESERVE_PREFIXES):
            return True
        if table in LOG_TABLES and not include_logs:
            return True
        return False

    def _targets(self, include_logs):
        return [t for t in self._all_tables() if not self._preserved(t, include_logs)]

    def _row_counts(self, tables):
        counts = {}
        with connection.cursor() as cur:
            for table in tables:
                cur.execute(f'SELECT COUNT(*) FROM "{table}"')
                count = cur.fetchone()[0]
                if count:
                    counts[table] = count
        return counts

    def _truncate(self, tables):
        """
        One TRUNCATE for all tables at once.

        Truncating them together lets Postgres satisfy mutual foreign keys that
        would deadlock a table-by-table delete. CASCADE picks up anything that
        references them — which should only ever be another business table; if
        it reaches something in the preserve list, the classification above is
        wrong and the error is the right outcome.
        """
        quoted = ', '.join(f'"{t}"' for t in tables)
        self.stdout.write(self.style.WARNING(f"\nTruncating {len(tables)} tables ..."))
        with connection.cursor() as cur:
            cur.execute(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")

    def _clear_mappings(self):
        from ...models import MigrationIssue, MigrationMap, MigrationRun
        maps = MigrationMap.objects.count()
        MigrationIssue.objects.all().delete()
        MigrationMap.objects.all().delete()
        MigrationRun.objects.all().delete()
        self.stdout.write(f"Cleared {maps} migration mapping(s) and their run history.")
