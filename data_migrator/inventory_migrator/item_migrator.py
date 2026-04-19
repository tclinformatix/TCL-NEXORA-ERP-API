"""
Item Migrator
Handles migration of Erp.Product records → Item via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .inventory_migration_mapper import InventoryMigrationMapper
from ..config import DataMigratorConfiguration
from inventory_management.models import Item, ItemSubCategory, UnitOfMeasure


class ItemMigrator:
    """Migrates Item records from old DB to new DB via Django ORM."""

    def __init__(self, old_cursor, mapper: InventoryMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'subcategory_not_found': 0,
            'unit_not_found': 0,
        }

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_items(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT p.ProductId, p.ProductCode, p.ProductName,
                   p.ProductSubCategoryId, p.UnitId,
                   COALESCE(sc.IsStockable, 1) AS IsStockable
            FROM {self.config.OLD_DB_TABLES['product']} p
            LEFT JOIN {self.config.OLD_DB_TABLES['product_subcategory']} sc
                ON p.ProductSubCategoryId = sc.ProductSubCategoryId
            WHERE p.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY p.ProductId
        """
        print(f"\n🔍 Fetching items from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} items")
        return results

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_item(self, old_item: Dict[str, Any]) -> Optional[uuid.UUID]:
        old_id = old_item['ProductId']

        if self.mapper.has_mapping('items', old_id):
            existing_uuid = self.mapper.get_item_uuid(old_id)
            print(f"  ⭐ Item ID {old_id} already migrated ({existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            product_code = (old_item.get('ProductCode') or '').strip()
            name = (old_item.get('ProductName') or '').strip()
            old_subcategory_id = old_item.get('ProductSubCategoryId')
            old_unit_id = old_item.get('UnitId')
            is_stockable = bool(old_item.get('IsStockable', 1))

            if not name:
                print(f"  ⚠️  Skipping Item ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            # SKU: use ProductCode or fall back to generated value (max 30 chars)
            sku = (product_code[:30] if product_code else f"SKU{old_id}")[:30]

            # Resolve sub-category
            if not old_subcategory_id:
                print(f"  ⚠️  Skipping Item ID {old_id}: missing sub-category ID")
                self.stats['failed'] += 1
                self.stats['subcategory_not_found'] += 1
                return None

            subcat_uuid = self.mapper.get_subcategory_uuid(old_subcategory_id)
            if not subcat_uuid:
                print(f"  ⚠️  Skipping Item ID {old_id}: "
                      f"SubCategory ID {old_subcategory_id} not migrated yet")
                self.stats['failed'] += 1
                self.stats['subcategory_not_found'] += 1
                return None

            try:
                subcat_obj = ItemSubCategory.objects.get(pk=subcat_uuid)
            except ItemSubCategory.DoesNotExist:
                print(f"  ⚠️  Skipping Item ID {old_id}: "
                      f"SubCategory UUID {subcat_uuid} not found in new DB")
                self.stats['failed'] += 1
                self.stats['subcategory_not_found'] += 1
                return None

            # Resolve unit of measure (all 3 UOM fields are required)
            if not old_unit_id:
                print(f"  ⚠️  Skipping Item ID {old_id}: no unit specified")
                self.stats['failed'] += 1
                self.stats['unit_not_found'] += 1
                return None

            unit_uuid = self.mapper.get_unit_uuid(old_unit_id)
            if not unit_uuid:
                print(f"  ⚠️  Skipping Item ID {old_id}: "
                      f"Unit ID {old_unit_id} not migrated yet")
                self.stats['failed'] += 1
                self.stats['unit_not_found'] += 1
                return None

            try:
                unit_obj = UnitOfMeasure.objects.get(pk=unit_uuid)
            except UnitOfMeasure.DoesNotExist:
                print(f"  ⚠️  Skipping Item ID {old_id}: "
                      f"UnitOfMeasure UUID {unit_uuid} not found in new DB")
                self.stats['failed'] += 1
                self.stats['unit_not_found'] += 1
                return None

            # Idempotency: check by (company, sku)
            existing = Item.objects.filter(
                company=self.config.COMPANY,
                sku=sku,
            ).first()
            if existing:
                print(f"  ℹ️  Item SKU '{sku}' already exists ({existing.pk})")
                self.mapper.add_mapping('items', old_id, existing.pk)
                self.stats['skipped'] += 1
                return existing.pk

            item = Item.objects.create(
                sku=sku,
                company=self.config.COMPANY,
                sub_category=subcat_obj,
                name=name[:200],
                base_uom=unit_obj,
                purchase_uom=unit_obj,
                sale_uom=unit_obj,
                is_stock_item=is_stockable,
                is_service=not is_stockable,
                is_producible=False,
                is_tool=False,
                min_stock_level=0,
                reorder_qty=0,
                is_batch_tracked=False,
                is_serial_tracked=False,
                is_active=True,
            )
            self.mapper.add_mapping('items', old_id, item.pk)
            print(f"  ✅ Item: {name} (SKU: {sku}) | {old_id} → {item.pk}")
            self.stats['migrated'] += 1
            return item.pk

        except Exception as e:
            print(f"  ❌ Error migrating Item ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📦 STARTING ITEM MIGRATION")
        print("=" * 70)

        old_items = self.fetch_old_items()
        self.stats['total'] = len(old_items)
        if not old_items:
            print("⚠️  No items found")
            return

        total_batches = (len(old_items) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_items))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for item in old_items[start:end]:
                self.migrate_item(item)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 ITEM MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:                {self.stats['total']}")
        print(f"  ✅ Migrated:          {self.stats['migrated']}")
        print(f"  ⭐ Skipped:           {self.stats['skipped']}")
        print(f"  ❌ Failed:            {self.stats['failed']}")
        print(f"  ⚠️  SubCat Not Found: {self.stats['subcategory_not_found']}")
        print(f"  ⚠️  Unit Not Found:   {self.stats['unit_not_found']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:             {rate:.1f}%")
        print("=" * 70 + "\n")
