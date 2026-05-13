"""
Category Migrator
Handles migration of Erp.ProductCategory records → ItemCategory via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .inventory_migration_mapper import InventoryMigrationMapper
from ..config import DataMigratorConfiguration
from inventory_management.models import ItemCategory


class CategoryMigrator:
    """Migrates Item Category records from old DB to new DB via Django ORM."""

    def __init__(self, old_cursor, mapper: InventoryMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_categories(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT ProductCategoryId, Name
            FROM {self.config.OLD_DB_TABLES['product_category']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY ProductCategoryId
        """
        print(f"\n🔍 Fetching categories from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} categories")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _generate_category_code(self, name: str, category_id: int) -> str:
        """Generate a unique category code: first 3 alpha chars + zero-padded ID."""
        prefix = ''.join(filter(str.isalpha, name))[:3].upper()
        if not prefix:
            prefix = 'CAT'
        return f"{prefix}{category_id:04d}"

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_category(self, old_category: Dict[str, Any]) -> Optional[uuid.UUID]:
        old_id = old_category['ProductCategoryId']

        if self.mapper.has_mapping('categories', old_id):
            existing_uuid = self.mapper.get_category_uuid(old_id)
            print(f"  ⭐ Category ID {old_id} already migrated ({existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            name = (old_category.get('Name') or '').strip()

            if not name:
                print(f"  ⚠️  Skipping Category ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            code = self._generate_category_code(name, old_id)

            # Idempotency: check by code (globally unique)
            existing = ItemCategory.objects.filter(code=code).first()
            if existing:
                print(f"  ℹ️  Category code '{code}' already exists ({existing.pk})")
                self.mapper.add_mapping('categories', old_id, existing.pk)
                self.stats['skipped'] += 1
                return existing.pk

            category = ItemCategory.objects.create(
                code=code,
                company=self.config.COMPANY,
                name=name[:100],
                valuation_method='WEIGHTED_AVG',
                is_active=True,
                category_priority=0,
            )
            self.mapper.add_mapping('categories', old_id, category.pk)
            print(f"  ✅ Category: {name} (code: {code}) | {old_id} → {category.pk}")
            self.stats['migrated'] += 1
            return category.pk

        except Exception as e:
            print(f"  ❌ Error migrating Category ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🗂️  STARTING ITEM CATEGORY MIGRATION")
        print("=" * 70)

        old_categories = self.fetch_old_categories()
        self.stats['total'] = len(old_categories)
        if not old_categories:
            print("⚠️  No categories found")
            return

        total_batches = (len(old_categories) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_categories))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for cat in old_categories[start:end]:
                self.migrate_category(cat)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 CATEGORY MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:     {self.stats['total']}")
        print(f"  ✅ Migrated: {self.stats['migrated']}")
        print(f"  ⭐ Skipped:  {self.stats['skipped']}")
        print(f"  ❌ Failed:   {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:   {rate:.1f}%")
        print("=" * 70 + "\n")
