"""
Cost Center Migrator (Dual-Table)
Handles migration of Accounting_CostCenter →
  Project    (project_management app)  AND
  CostCenter (cost_center app)
via Django ORM.

Dependency: CostCenterType migration must be completed first.
"""
import uuid
from typing import List, Dict, Any, Optional, Tuple
from .project_migration_mapper import ProjectMigrationMapper
from ...config import DataMigratorConfiguration
from project_management.models import Project, ProjectType
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import EmployeeModelSnapshot


class CostCenterMigrator:
    """
    Migrates each old CostCenter into BOTH a new Project
    and a new CostCenter record.
    """

    def __init__(self, old_cursor, mapper: ProjectMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'type_not_found': 0,
        }

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_cost_centers(self) -> List[Dict[str, Any]]:
        query = f"""
            SELECT CostCenterId, Name, ShortName, CostCenterTypeId, ManagerId
            FROM {self.config.OLD_DB_TABLES['cost_center']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY CostCenterId
        """
        print(f"\n🔍 Fetching cost centers from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} cost centers")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _generate_project_code(self, name: str, old_id: int) -> str:
        """Generate deterministic project_code: {3-ALPHA}{ID:04d}, e.g. 'TCL0138'."""
        prefix = ''.join(filter(str.isalpha, name))[:3].upper()
        if not prefix:
            prefix = 'PRJ'
        return f"{prefix}{old_id:04d}"

    def _resolve_manager(self, old_manager_id: Any) -> Optional[EmployeeModelSnapshot]:
        if not old_manager_id:
            return None
        employee_id = f"{self.config.EMPLOYEE_ID_PREFIX}{old_manager_id}"
        try:
            return EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        except EmployeeModelSnapshot.DoesNotExist:
            print(f"      ⚠️  Manager '{employee_id}' not found — setting to None")
            return None

    # ------------------------------------------------------------------
    # Migrate
    # ------------------------------------------------------------------

    def migrate_cost_center(self, old_cc: Dict[str, Any]) -> Optional[Tuple[str, uuid.UUID]]:
        old_id = old_cc['CostCenterId']

        if self.mapper.has_center_mapping(old_id):
            existing = self.mapper.get_center_mapping(old_id)
            print(f"  ⭐ CostCenter ID {old_id} already migrated "
                  f"(Project: {existing['project_code']} | CC: {existing['cost_center_uuid']})")
            self.stats['skipped'] += 1
            return existing['project_code'], existing['cost_center_uuid']

        try:
            name = (old_cc.get('Name') or '').strip()
            short_name = (old_cc.get('ShortName') or '').strip() or None
            old_type_id = old_cc.get('CostCenterTypeId')
            old_manager_id = old_cc.get('ManagerId')

            if not name:
                print(f"  ⚠️  Skipping CostCenter ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            # Resolve type mappings
            project_type_obj = None
            cc_type_obj = None
            if old_type_id:
                type_map = self.mapper.get_type_mapping(old_type_id)
                if type_map:
                    try:
                        project_type_obj = ProjectType.objects.get(pk=type_map['project_type_uuid'])
                        cc_type_obj = CostCenterType.objects.get(pk=type_map['cost_center_type_uuid'])
                    except (ProjectType.DoesNotExist, CostCenterType.DoesNotExist):
                        pass
                else:
                    print(f"      ⚠️  CostCenterType ID {old_type_id} not in mapping — types will be None")
                    self.stats['type_not_found'] += 1

            # Resolve manager
            manager_obj = self._resolve_manager(old_manager_id)

            # Generate deterministic project_code
            project_code = self._generate_project_code(name, old_id)[:20]

            # ---- Project (idempotency by project_code) ----
            project_obj = Project.objects.filter(project_code=project_code).first()
            if project_obj:
                print(f"  ℹ️  Project '{project_code}' already exists")
            else:
                project_obj = Project(
                    project_code=project_code,
                    project_type=project_type_obj,
                    project_name=name[:100],
                    short_name=short_name[:50] if short_name else None,
                    manager=manager_obj,
                    project_value=None,
                )
                # Bypass auto-generation (project_code is set) but still save
                # We use save() directly; full_clean() validates only project_value > 0
                project_obj.save()
                print(f"  ✅ Project: {name} | code={project_code}")

            # ---- CostCenter (idempotency by name under same type) ----
            cc_obj = CostCenter.objects.filter(
                cost_center_name=name,
                cost_center_type=cc_type_obj,
            ).first()
            if cc_obj:
                print(f"  ℹ️  CostCenter '{name}' already exists ({cc_obj.pk})")
                cc_uuid = cc_obj.pk
            else:
                cc_obj = CostCenter.objects.create(
                    cost_center_type=cc_type_obj,
                    cost_center_project=project_obj,
                    cost_center_name=name[:100],
                    short_name=short_name[:50] if short_name else None,
                    manager=manager_obj,
                )
                cc_uuid = cc_obj.pk
                print(f"  ✅ CostCenter: {name} | {cc_uuid}")

            self.mapper.add_center_mapping(old_id, project_code, cc_uuid)
            print(f"  → Mapped old ID {old_id}: Project={project_code} | CostCenter={cc_uuid}")
            self.stats['migrated'] += 1
            return project_code, cc_uuid

        except Exception as e:
            print(f"  ❌ Error migrating CostCenter ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🏗️  STARTING COST CENTER MIGRATION  (DUAL-TABLE)")
        print("    Creates: Project + CostCenter")
        print("=" * 70)

        old_centers = self.fetch_old_cost_centers()
        self.stats['total'] = len(old_centers)
        if not old_centers:
            print("⚠️  No cost centers found")
            return

        total_batches = (len(old_centers) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_centers))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for cc in old_centers[start:end]:
                self.migrate_cost_center(cc)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 COST CENTER MIGRATION STATISTICS (DUAL-TABLE)")
        print("=" * 70)
        print(f"  Total:                {self.stats['total']}")
        print(f"  ✅ Migrated (× 2):    {self.stats['migrated']}")
        print(f"  ⭐ Skipped:           {self.stats['skipped']}")
        print(f"  ❌ Failed:            {self.stats['failed']}")
        print(f"  ⚠️  Type Not Found:   {self.stats['type_not_found']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:              {rate:.1f}%")
        print("=" * 70 + "\n")
