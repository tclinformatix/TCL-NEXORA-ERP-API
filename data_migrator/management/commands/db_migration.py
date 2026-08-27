"""
Health check for the migration's two endpoints.

The Nexora side is checked through the Django ORM on purpose: that is the only
connection the migration writes through, so checking anything else would give a
false green (it did — the old version checked a psycopg2 connection pointed at a
different database than the one the ORM writes to).
"""
from django.core.management.base import BaseCommand
from django.db import connection as django_connection

from ...config import DataMigratorConfiguration
from ...connection import MSSM


class Command(BaseCommand):
    help = "Check connectivity to the KGeCom (source) and Nexora (target) databases"

    def add_arguments(self, parser):
        parser.add_argument(
            '--check-db-health',
            action='store_true',
            help="Check that both the KGeCom and Nexora databases are reachable",
        )

    def handle(self, *args, **options):
        if not options['check_db_health']:
            self.stdout.write("Nothing to do. Pass --check-db-health.")
            return

        ok = True
        mssm = MSSM()

        # ---------------------------------------------------------------- old
        self.stdout.write(f"Checking KGeCom MSSQL DB ({mssm.describe()}) ...")
        try:
            conn = mssm.get_old_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM sys.tables")
            table_count = cur.fetchone()[0]
            conn.close()
            self.stdout.write(self.style.SUCCESS(
                f"  OK - KGeCom reachable, {table_count} tables"
            ))
        except Exception as exc:
            ok = False
            self.stdout.write(self.style.ERROR(f"  FAILED - {exc}"))

        # ---------------------------------------------------------------- new
        db = django_connection.settings_dict
        self.stdout.write(
            f"Checking Nexora PostgreSQL DB ({db.get('HOST')}/{db.get('NAME')}) ..."
        )
        try:
            with django_connection.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            self.stdout.write(self.style.SUCCESS("  OK - Nexora reachable"))
        except Exception as exc:
            ok = False
            self.stdout.write(self.style.ERROR(f"  FAILED - {exc}"))

        # ------------------------------------------------------------ company
        self.stdout.write("Resolving migration target company ...")
        try:
            company = DataMigratorConfiguration.COMPANY
            self.stdout.write(self.style.SUCCESS(
                f"  OK - {company.company_name} ({company.pk})"
            ))
            self.stdout.write(
                f"  Source company: CompanyId = {DataMigratorConfiguration.COMPANY_ID_OLD}"
            )
        except Exception as exc:
            ok = False
            self.stdout.write(self.style.ERROR(f"  FAILED - {exc}"))

        if not ok:
            self.stdout.write(self.style.ERROR("\nHealth check failed."))
            return
        self.stdout.write(self.style.SUCCESS("\nAll endpoints healthy."))
