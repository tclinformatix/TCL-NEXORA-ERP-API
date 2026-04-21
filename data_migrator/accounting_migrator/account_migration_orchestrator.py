import datetime
from typing import Optional

from ..config import DataMigratorConfiguration
from .coa_migrator.coa_mapper import COAMigrationMapper
from .coa_migrator.coa_migrator import COAMigrator


class AccountMigrationOrchestrator:
    """
    Orchestrates the full Chart of Accounts migration from KGeCom (MSSQL)
    into Nexora ERP.

    Only the old (MSSQL) connection is passed in; all writes to the new
    database go through Django ORM inside COAMigrator.
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()
        self.mapper = COAMigrationMapper(
            mapping_file_path=f'{self.config.MAPPING_FOLDER_PATH}/{self.config.COA_MAPPING_FILE}'
        )

        self.coa_migrator = COAMigrator(
            old_db_cursor=self.old_db_cursor,
            mapper=self.mapper,
            config=self.config,
        )

        self.start_time: Optional[datetime.datetime] = None
        self.end_time: Optional[datetime.datetime] = None

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def run_migration(self, batch_size: int = None) -> None:
        """Execute the full COA migration and report elapsed time."""
        self.start_time = datetime.datetime.now()

        print("\n" + "=" * 70)
        print("🚀  ACCOUNT MIGRATION ORCHESTRATOR  –  KGeCom → Nexora ERP")
        print("=" * 70)
        print(f"   Old Company ID : {self.config.COMPANY_ID_OLD}")
        print(f"   New Company ID : {self.config.COMPANY_ID_NEW}")
        print(f"   Mapping file   : {self.config.MAPPING_FOLDER_PATH}/{self.config.COA_MAPPING_FILE}")

        self.coa_migrator.migrate_all(batch_size=batch_size)

        self.end_time = datetime.datetime.now()
        elapsed = (self.end_time - self.start_time).total_seconds()
        print(f"\n⏱   Total elapsed time: {elapsed:.1f}s")

    def get_stats(self) -> dict:
        """Return migration statistics from the underlying migrator."""
        return dict(self.coa_migrator.stats)

    def cleanup(self) -> None:
        """Close the old-DB cursor and connection."""
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
        try:
            self.old_connection.close()
        except Exception:
            pass
