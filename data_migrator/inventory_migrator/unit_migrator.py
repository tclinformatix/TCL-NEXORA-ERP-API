"""
Unit Migrator
Handles migration of Erp.unit records → UnitOfMeasure via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .inventory_migration_mapper import InventoryMigrationMapper
from ..config import DataMigratorConfiguration
from inventory_management.models import UnitOfMeasure


class UnitMigrator:
    """Migrates Unit-of-Measure records from old DB to new DB via Django ORM."""

    def __init__(self, old_cursor, mapper: InventoryMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_units(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT UnitId, Name, ShortName
            FROM {self.config.OLD_DB_TABLES['unit']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY UnitId
        """
        print(f"\n🔍 Fetching units from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} units")
        return results

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_unit(self, old_unit: Dict[str, Any]) -> Optional[uuid.UUID]:
        old_id = old_unit['UnitId']

        if self.mapper.has_mapping('units', old_id):
            existing_uuid = self.mapper.get_unit_uuid(old_id)
            print(f"  ⭐ Unit ID {old_id} already migrated ({existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            name = (old_unit.get('Name') or '').strip()
            symbol = (old_unit.get('ShortName') or '').strip()

            if not name or not symbol:
                print(f"  ⚠️  Skipping Unit ID {old_id}: missing name or symbol")
                self.stats['failed'] += 1
                return None

            # Idempotency: check by (company, name, symbol)
            existing = UnitOfMeasure.objects.filter(
                company=self.config.COMPANY,
                name=name,
                symbol=symbol,
            ).first()
            if existing:
                print(f"  ℹ️  Unit '{name} ({symbol})' already exists ({existing.pk})")
                self.mapper.add_mapping('units', old_id, existing.pk)
                self.stats['skipped'] += 1
                return existing.pk

            uom = UnitOfMeasure.objects.create(
                company=self.config.COMPANY,
                name=name[:100],
                symbol=symbol[:100],
            )
            self.mapper.add_mapping('units', old_id, uom.pk)
            print(f"  ✅ Unit: {name} ({symbol}) | {old_id} → {uom.pk}")
            self.stats['migrated'] += 1
            return uom.pk

        except Exception as e:
            print(f"  ❌ Error migrating Unit ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📏 STARTING UNIT OF MEASURE MIGRATION")
        print("=" * 70)

        old_units = self.fetch_old_units()
        self.stats['total'] = len(old_units)
        if not old_units:
            print("⚠️  No units found")
            return

        total_batches = (len(old_units) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_units))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for unit in old_units[start:end]:
                self.migrate_unit(unit)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 UNIT MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:     {self.stats['total']}")
        print(f"  ✅ Migrated: {self.stats['migrated']}")
        print(f"  ⭐ Skipped:  {self.stats['skipped']}")
        print(f"  ❌ Failed:   {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:   {rate:.1f}%")
        print("=" * 70 + "\n")
