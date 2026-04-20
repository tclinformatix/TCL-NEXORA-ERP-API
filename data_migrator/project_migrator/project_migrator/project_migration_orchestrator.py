"""
Project Migration Orchestrator
Coordinates the 2-step project / cost-center migration pipeline:
  Step 1 – CostCenterType  (Accounting_CostCenterType → ProjectType + CostCenterType)
  Step 2 – CostCenter      (Accounting_CostCenter     → Project    + CostCenter)
"""
import os
from ...config import DataMigratorConfiguration
from .project_migration_mapper import ProjectMigrationMapper
from .cost_center_type_migrator import CostCenterTypeMigrator
from .cost_center_migrator import CostCenterMigrator


class ProjectMigrationOrchestrator:
    """
    Orchestrates the full project / cost-center migration pipeline.
    All writes go through Django ORM; old_connection is used only for reads.
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()

        proj_map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.PROJECT_MAPPING_FILE,
        )
        cc_compat_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.COST_CENTER_MAPPING_FILE,
        )
        # Flat project code compat file for bank mapper
        proj_compat_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.PROJECT_CODE_COMPAT_FILE,
        )

        self.mapper = ProjectMigrationMapper(
            mapping_file_path=proj_map_path,
            cc_compat_file=cc_compat_path,
            proj_compat_file=proj_compat_path,
        )

        self.type_migrator = CostCenterTypeMigrator(self.old_db_cursor, self.mapper, self.config)
        self.center_migrator = CostCenterMigrator(self.old_db_cursor, self.mapper, self.config)

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_migration(self, batch_size: int = 100) -> None:
        """Run the full 2-step migration in dependency order."""
        self.type_migrator.migrate_all(batch_size=batch_size)
        self.center_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_types_only(self, batch_size: int = 100) -> None:
        self.type_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_centers_only(self, batch_size: int = 100) -> None:
        self.center_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        return {
            'types': dict(self.type_migrator.stats),
            'centers': dict(self.center_migrator.stats),
        }

    def cleanup(self) -> None:
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
