"""
Cost Center Type Migrator (Dual-Table)
Handles migration of Accounting_CostCenterType →
  ProjectType  (project_management app)  AND
  CostCenterType (cost_center app)
via Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional, Tuple
from .project_migration_mapper import ProjectMigrationMapper
from ...config import DataMigratorConfiguration
from project_management.models import ProjectType
from cost_center.models import CostCenterType


class CostCenterTypeMigrator:
    """
    Migrates each old CostCenterType into BOTH a new ProjectType
    and a new CostCenterType record (same type_name, same company).
    """

    def __init__(self, old_cursor, mapper: ProjectMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_types(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT CostCenterTypeId, Name
            FROM {self.config.OLD_DB_TABLES['cost_center_type']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY CostCenterTypeId
        """
        print(f"\n🔍 Fetching cost-center types from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} cost-center types")
        return results

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_type(self, old_type: Dict[str, Any]) -> Optional[Tuple[uuid.UUID, uuid.UUID]]:
        old_id = old_type['CostCenterTypeId']

        if self.mapper.has_type_mapping(old_id):
            existing = self.mapper.get_type_mapping(old_id)
            print(f"  ⭐ CostCenterType ID {old_id} already migrated")
            self.stats['skipped'] += 1
            return existing['project_type_uuid'], existing['cost_center_type_uuid']

        try:
            type_name = (old_type.get('Name') or '').strip()
            if not type_name:
                print(f"  ⚠️  Skipping CostCenterType ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            # ---- ProjectType ----
            pt = ProjectType.objects.filter(
                company=self.config.COMPANY, type_name=type_name
            ).first()
            if pt:
                print(f"  ℹ️  ProjectType '{type_name}' already exists ({pt.pk})")
                pt_uuid = pt.pk
            else:
                pt = ProjectType.objects.create(
                    company=self.config.COMPANY,
                    type_name=type_name[:100],
                )
                pt_uuid = pt.pk
                print(f"  ✅ ProjectType: {type_name} → {pt_uuid}")

            # ---- CostCenterType ----
            cct = CostCenterType.objects.filter(
                company=self.config.COMPANY, type_name=type_name
            ).first()
            if cct:
                print(f"  ℹ️  CostCenterType '{type_name}' already exists ({cct.pk})")
                cct_uuid = cct.pk
            else:
                cct = CostCenterType.objects.create(
                    company=self.config.COMPANY,
                    type_name=type_name[:100],
                )
                cct_uuid = cct.pk
                print(f"  ✅ CostCenterType: {type_name} → {cct_uuid}")

            self.mapper.add_type_mapping(old_id, pt_uuid, cct_uuid)
            print(f"  → Mapped old ID {old_id}: ProjectType={pt_uuid} | CostCenterType={cct_uuid}")
            self.stats['migrated'] += 1
            return pt_uuid, cct_uuid

        except Exception as e:
            print(f"  ❌ Error migrating CostCenterType ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🏷️  STARTING COST-CENTER TYPE MIGRATION  (DUAL-TABLE)")
        print("    Creates: ProjectType + CostCenterType")
        print("=" * 70)

        old_types = self.fetch_old_types()
        self.stats['total'] = len(old_types)
        if not old_types:
            print("⚠️  No cost-center types found")
            return

        total_batches = (len(old_types) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_types))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for t in old_types[start:end]:
                self.migrate_type(t)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 COST-CENTER TYPE MIGRATION STATISTICS (DUAL-TABLE)")
        print("=" * 70)
        print(f"  Total:     {self.stats['total']}")
        print(f"  ✅ Migrated (× 2): {self.stats['migrated']}")
        print(f"  ⭐ Skipped:        {self.stats['skipped']}")
        print(f"  ❌ Failed:         {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:          {rate:.1f}%")
        print("=" * 70 + "\n")
