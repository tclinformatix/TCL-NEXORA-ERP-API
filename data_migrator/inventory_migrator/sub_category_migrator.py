"""
Sub-Category Migrator
Handles migration of Erp.ProductSubCategory records → ItemSubCategory via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .inventory_migration_mapper import InventoryMigrationMapper
from ..config import DataMigratorConfiguration
from inventory_management.models import ItemCategory, ItemSubCategory


class SubCategoryMigrator:
    """Migrates Item Sub-Category records from old DB to new DB via Django ORM."""

    def __init__(self, old_cursor, mapper: InventoryMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_subcategories(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT ProductSubCategoryId, ProductCategoryId, Name
            FROM {self.config.OLD_DB_TABLES['product_subcategory']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY ProductSubCategoryId
        """
        print(f"\n🔍 Fetching sub-categories from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} sub-categories")
        return results

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_subcategory(self, old_sub: Dict[str, Any]) -> Optional[uuid.UUID]:
        old_id = old_sub['ProductSubCategoryId']

        if self.mapper.has_mapping('subcategories', old_id):
            existing_uuid = self.mapper.get_subcategory_uuid(old_id)
            print(f"  ⭐ SubCategory ID {old_id} already migrated ({existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            name = (old_sub.get('Name') or '').strip()
            old_category_id = old_sub.get('ProductCategoryId')

            if not name:
                print(f"  ⚠️  Skipping SubCategory ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            if not old_category_id:
                print(f"  ⚠️  Skipping SubCategory ID {old_id}: missing category ID")
                self.stats['failed'] += 1
                return None

            # Resolve parent category
            category_uuid = self.mapper.get_category_uuid(old_category_id)
            if not category_uuid:
                print(f"  ⚠️  Skipping SubCategory ID {old_id}: "
                      f"Category ID {old_category_id} not migrated yet")
                self.stats['failed'] += 1
                return None

            try:
                category_obj = ItemCategory.objects.get(pk=category_uuid)
            except ItemCategory.DoesNotExist:
                print(f"  ⚠️  Skipping SubCategory ID {old_id}: "
                      f"Category UUID {category_uuid} not found in new DB")
                self.stats['failed'] += 1
                return None

            # Idempotency: check by (category, name)
            existing = ItemSubCategory.objects.filter(
                category=category_obj,
                name=name,
            ).first()
            if existing:
                print(f"  ℹ️  SubCategory '{name}' under '{category_obj.name}' already exists ({existing.pk})")
                self.mapper.add_mapping('subcategories', old_id, existing.pk)
                self.stats['skipped'] += 1
                return existing.pk

            subcat = ItemSubCategory.objects.create(
                category=category_obj,
                name=name[:100],
            )
            self.mapper.add_mapping('subcategories', old_id, subcat.pk)
            print(f"  ✅ SubCategory: {name} (under {category_obj.name}) | {old_id} → {subcat.pk}")
            self.stats['migrated'] += 1
            return subcat.pk

        except Exception as e:
            print(f"  ❌ Error migrating SubCategory ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📂 STARTING ITEM SUB-CATEGORY MIGRATION")
        print("=" * 70)

        old_subs = self.fetch_old_subcategories()
        self.stats['total'] = len(old_subs)
        if not old_subs:
            print("⚠️  No sub-categories found")
            return

        total_batches = (len(old_subs) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_subs))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for sub in old_subs[start:end]:
                self.migrate_subcategory(sub)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 SUB-CATEGORY MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:     {self.stats['total']}")
        print(f"  ✅ Migrated: {self.stats['migrated']}")
        print(f"  ⭐ Skipped:  {self.stats['skipped']}")
        print(f"  ❌ Failed:   {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:   {rate:.1f}%")
        print("=" * 70 + "\n")
