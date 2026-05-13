"""
Warehouse Migrator
Handles migration of Erp.StockInfo records → Warehouse via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .inventory_migration_mapper import InventoryMigrationMapper
from ..config import DataMigratorConfiguration
from inventory_management.warehouse_management.models import Warehouse


class WarehouseMigrator:
    """Migrates Warehouse records from old DB (StockInfo) to new DB via Django ORM."""

    def __init__(self, old_cursor, mapper: InventoryMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_warehouses(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT StockInfoId, Name, Code, StockType, IsActive
            FROM {self.config.OLD_DB_TABLES['stock_info']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY StockInfoId
        """
        print(f"\n🔍 Fetching warehouses (StockInfo) from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} warehouse records")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _map_warehouse_type(self, stock_type: Optional[str]) -> str:
        """Map old StockType (D/C/S/P/NULL) to new warehouse_type choice."""
        st = (stock_type or '').strip().upper()
        return self.config.STOCK_TYPE_MAPPING.get(st, self.config.STOCK_TYPE_MAPPING.get('', 'CENTRAL'))

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_warehouse(self, old_wh: Dict[str, Any]) -> Optional[uuid.UUID]:
        old_id = old_wh['StockInfoId']

        if self.mapper.has_mapping('warehouses', old_id):
            existing_uuid = self.mapper.get_warehouse_uuid(old_id)
            print(f"  ⭐ StockInfo ID {old_id} already migrated ({existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            code = (old_wh.get('Code') or '').strip()
            name = (old_wh.get('Name') or '').strip()
            stock_type = old_wh.get('StockType')
            is_active = bool(old_wh.get('IsActive', 1))

            if not code:
                print(f"  ⚠️  Skipping StockInfo ID {old_id}: missing code")
                self.stats['failed'] += 1
                return None

            if not name:
                print(f"  ⚠️  Skipping StockInfo ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            warehouse_type = self._map_warehouse_type(stock_type)

            # Idempotency: code is globally unique on Warehouse
            existing = Warehouse.objects.filter(code=code[:50]).first()
            if existing:
                print(f"  ℹ️  Warehouse code '{code}' already exists ({existing.pk})")
                self.mapper.add_mapping('warehouses', old_id, existing.pk)
                self.stats['skipped'] += 1
                return existing.pk

            warehouse = Warehouse.objects.create(
                code=code[:50],
                name=name[:255],
                warehouse_type=warehouse_type,
                project=None,
                cost_center=None,
                address='',
                is_active=is_active,
            )
            self.mapper.add_mapping('warehouses', old_id, warehouse.pk)
            print(f"  ✅ Warehouse: {code} - {name} (type: {warehouse_type}) | {old_id} → {warehouse.pk}")
            self.stats['migrated'] += 1
            return warehouse.pk

        except Exception as e:
            print(f"  ❌ Error migrating StockInfo ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🏭 STARTING WAREHOUSE MIGRATION")
        print("=" * 70)

        old_warehouses = self.fetch_old_warehouses()
        self.stats['total'] = len(old_warehouses)
        if not old_warehouses:
            print("⚠️  No warehouse records found")
            return

        total_batches = (len(old_warehouses) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_warehouses))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for wh in old_warehouses[start:end]:
                self.migrate_warehouse(wh)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 WAREHOUSE MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:     {self.stats['total']}")
        print(f"  ✅ Migrated: {self.stats['migrated']}")
        print(f"  ⭐ Skipped:  {self.stats['skipped']}")
        print(f"  ❌ Failed:   {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:   {rate:.1f}%")
        print("=" * 70 + "\n")
