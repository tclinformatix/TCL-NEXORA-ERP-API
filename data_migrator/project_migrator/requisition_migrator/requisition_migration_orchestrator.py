"""
Requisition Migration Orchestrator
Coordinates the Requisition + RequisitionLineItem migration pipeline.
"""
import os
from ...config import DataMigratorConfiguration
from .requisition_migration_mapper import RequisitionMigrationMapper
from .requisition_migrator import RequisitionMigrator


class RequisitionMigrationOrchestrator:
    """
    Thin orchestrator: wires config, mapper, and migrator together.
    The admin view calls run_* methods directly.
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()
        self.config = DataMigratorConfiguration()

        map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.REQUISITION_MAPPING_FILE,
        )
        self.mapper = RequisitionMigrationMapper(mapping_file_path=map_path)
        self.migrator = RequisitionMigrator(self.old_db_cursor, self.mapper, self.config)

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_full_migration(self, batch_size: int = 100) -> None:
        """Migrate BOQ requisitions first, then General."""
        self.migrator.migrate_all(
            migrate_boq=True,
            migrate_general=True,
            batch_size=batch_size,
        )
        self.mapper.save()

    def run_boq_only(self, batch_size: int = 100) -> None:
        self.migrator.migrate_all(
            migrate_boq=True,
            migrate_general=False,
            batch_size=batch_size,
        )
        self.mapper.save()

    def run_general_only(self, batch_size: int = 100) -> None:
        self.migrator.migrate_all(
            migrate_boq=False,
            migrate_general=True,
            batch_size=batch_size,
        )
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        return dict(self.migrator.stats)

    def cleanup(self) -> None:
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
