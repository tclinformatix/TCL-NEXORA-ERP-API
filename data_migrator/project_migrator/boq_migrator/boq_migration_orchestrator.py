"""
BOQ Migration Orchestrator
Coordinates the 3-step BOQ + Budget migration pipeline:
  Step 1 – ProjectWorks  (Erp.OrderMaster     → ProjectWorks)
  Step 2 – BOQHeaders    (Erp.OrderMaster     → BOQHeader)
             LineItems   (Erp.OrderDetail     → BOQHeaderLineItem)
  Step 3 – Budget        (Erp.FinishProductBOM → BOQBudgetingHeader
                                                + BOQBudgetVersion
                                                + BOQBudgetingLine)
"""
import os
from ...config import DataMigratorConfiguration
from .boq_migration_mapper import BOQMigrationMapper
from ..project_migrator.project_works_migrator import ProjectWorksMigrator
from .boq_header_migrator import BOQHeaderMigrator
from .budget_migrator import BudgetMigrator


class BOQMigrationOrchestrator:
    """
    Orchestrates the full BOQ migration pipeline.
    All writes use Django ORM; old_connection cursor is read-only.
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()

        map_path = os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.BOQ_MAPPING_FILE)
        self.mapper = BOQMigrationMapper(mapping_file_path=map_path)

        self.project_works_migrator = ProjectWorksMigrator(
            self.old_db_cursor, self.mapper, self.config
        )
        self.boq_header_migrator = BOQHeaderMigrator(
            self.old_db_cursor, self.mapper, self.config
        )
        self.budget_migrator = BudgetMigrator(
            self.old_db_cursor, self.mapper, self.config
        )

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_migration(self, batch_size: int = 100) -> None:
        """Run the full 3-step migration in dependency order."""
        self.project_works_migrator.migrate_all(batch_size=batch_size)
        self.boq_header_migrator.migrate_all(batch_size=batch_size)
        self.budget_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_project_works_only(self, batch_size: int = 100) -> None:
        self.project_works_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_boq_only(self, batch_size: int = 100) -> None:
        self.boq_header_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_budget_only(self, batch_size: int = 100) -> None:
        self.budget_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        return {
            'project_works': dict(self.project_works_migrator.stats),
            'boq_headers': dict(self.boq_header_migrator.stats),
            'budget': dict(self.budget_migrator.stats),
        }

    def cleanup(self) -> None:
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
