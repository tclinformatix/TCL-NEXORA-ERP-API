"""
Inventory Migration Orchestrator
Coordinates the 5-step inventory migration pipeline:
  Step 1 – Units of Measure   (Erp.unit → UnitOfMeasure)
  Step 2 – Item Categories    (Erp.ProductCategory → ItemCategory)
  Step 3 – Item Sub-Categories(Erp.ProductSubCategory → ItemSubCategory)
  Step 4 – Items              (Erp.Product → Item)
  Step 5 – Warehouses         (Erp.StockInfo → Warehouse)
"""
import os
from ..config import DataMigratorConfiguration
from .inventory_migration_mapper import InventoryMigrationMapper
from .unit_migrator import UnitMigrator
from .category_migrator import CategoryMigrator
from .sub_category_migrator import SubCategoryMigrator
from .item_migrator import ItemMigrator
from .warehouse_migrator import WarehouseMigrator


class InventoryMigrationOrchestrator:
    """
    Orchestrates the full inventory migration pipeline.
    All writes go through Django ORM; the old_connection is used only for reads.
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()

        inv_map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.INVENTORY_MAPPING_FILE,
        )
        self.mapper = InventoryMigrationMapper(mapping_file_path=inv_map_path)

        self.unit_migrator = UnitMigrator(self.old_db_cursor, self.mapper, self.config)
        self.category_migrator = CategoryMigrator(self.old_db_cursor, self.mapper, self.config)
        self.subcategory_migrator = SubCategoryMigrator(self.old_db_cursor, self.mapper, self.config)
        self.item_migrator = ItemMigrator(self.old_db_cursor, self.mapper, self.config)
        self.warehouse_migrator = WarehouseMigrator(self.old_db_cursor, self.mapper, self.config)

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_migration(self, batch_size: int = 100) -> None:
        """Run the full 5-step migration in dependency order."""
        self.unit_migrator.migrate_all(batch_size=batch_size)
        self.category_migrator.migrate_all(batch_size=batch_size)
        self.subcategory_migrator.migrate_all(batch_size=batch_size)
        self.item_migrator.migrate_all(batch_size=batch_size)
        self.warehouse_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_units_only(self, batch_size: int = 100) -> None:
        self.unit_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_categories_only(self, batch_size: int = 100) -> None:
        self.category_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_subcategories_only(self, batch_size: int = 100) -> None:
        self.subcategory_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_items_only(self, batch_size: int = 100) -> None:
        self.item_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_warehouses_only(self, batch_size: int = 100) -> None:
        self.warehouse_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return per-step stats for display in the admin results page."""
        return {
            'units': dict(self.unit_migrator.stats),
            'categories': dict(self.category_migrator.stats),
            'subcategories': dict(self.subcategory_migrator.stats),
            'items': dict(self.item_migrator.stats),
            'warehouses': dict(self.warehouse_migrator.stats),
        }

    def cleanup(self) -> None:
        """Close the old DB cursor."""
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
