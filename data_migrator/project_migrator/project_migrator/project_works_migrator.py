"""
Project Works Migrator
Migrates Erp.OrderMaster → ProjectWorks (Step 1 of BOQ pipeline)

  project_work_id  = OrderMaster.OrderNo  (unique char PK, max 30)
  project_work_name = OrderMaster.CustomerPONo or 'Work {OrderMasterId}'
  project           = resolved from CostCenterId via project_migration_mappings.json
  project_work_status = mapped from OrderMaster.Status
"""
import json
from collections import defaultdict
from pathlib import Path

from ...config import DataMigratorConfiguration
from ..boq_migrator.boq_migration_mapper import BOQMigrationMapper

_STATUS_MAP = {0: 'pending', 1: 'planned', 2: 'in_progress', 3: 'completed', 4: 'cancelled'}


class ProjectWorksMigrator:
    def __init__(self, old_cursor, mapper: BOQMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = defaultdict(int)
        self._project_code_map = self._load_project_code_map()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_project_code_map(self) -> dict:
        """Load flat compat file: old_cost_center_id → project_code."""
        path = Path(self.config.MAPPING_FOLDER_PATH) / self.config.PROJECT_CODE_COMPAT_FILE
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return {}

    def _get_project_code(self, old_cc_id) -> str:
        return self._project_code_map.get(str(old_cc_id), '')

    def _map_status(self, status_val) -> str:
        return _STATUS_MAP.get(status_val, 'pending')

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_old_orders(self) -> list:
        table = self.config.OLD_DB_TABLES['order_master']
        sql = f"""
            SELECT OrderMasterId, OrderNo, CustomerPONo, CostCenterId,
                   Status, OrderDate, ExpectedDeliveryDate
            FROM {table}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY OrderMasterId
        """
        self.old_cursor.execute(sql)
        cols = [c[0] for c in self.old_cursor.description]
        rows = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]
        self.stats['total'] = len(rows)
        print(f"  [ProjectWorks] Found {len(rows)} OrderMasters")
        return rows

    # ------------------------------------------------------------------
    # Migrate one
    # ------------------------------------------------------------------

    def migrate_one(self, row: dict):
        old_id = row['OrderMasterId']

        if self.mapper.has_project_work(old_id):
            self.stats['skipped'] += 1
            print(f"    Skip OM {old_id}: already mapped → {self.mapper.get_project_work(old_id)}")
            return self.mapper.get_project_work(old_id)

        old_cc_id = row.get('CostCenterId')
        if not old_cc_id:
            print(f"    Skip OM {old_id}: no CostCenterId")
            self.stats['failed'] += 1
            self.stats['no_project'] += 1
            return None

        project_code = self._get_project_code(old_cc_id)
        if not project_code:
            print(f"    Skip OM {old_id}: CostCenter {old_cc_id} not mapped to project")
            self.stats['failed'] += 1
            self.stats['no_project'] += 1
            return None

        order_no = (row.get('OrderNo') or '').strip()
        if not order_no:
            print(f"    Skip OM {old_id}: OrderNo is NULL/empty")
            self.stats['failed'] += 1
            return None

        project_work_id = order_no[:30]
        work_name = ((row.get('CustomerPONo') or '').strip() or f'Work {old_id}')[:100]

        try:
            from project_management.models import ProjectWorks, Project

            # Idempotency: check DB by PK
            existing = ProjectWorks.objects.filter(project_work_id=project_work_id).first()
            if existing:
                self.mapper.add_project_work(old_id, project_work_id)
                self.stats['skipped'] += 1
                return project_work_id

            project_obj = Project.objects.get(project_code=project_code)
            work_status = self._map_status(row.get('Status'))

            pw = ProjectWorks(
                project_work_id=project_work_id,
                project=project_obj,
                project_work_name=work_name,
                project_work_status=work_status,
            )
            pw.save()  # calls full_clean() — validates no circular parent

            self.mapper.add_project_work(old_id, project_work_id)
            self.stats['migrated'] += 1
            print(f"    OM {old_id} → ProjectWork '{project_work_id}' (Project: {project_code})")
            return project_work_id

        except Exception as exc:
            print(f"    ProjectWork ERROR OM {old_id}: {exc}")
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    # ------------------------------------------------------------------
    # Migrate all
    # ------------------------------------------------------------------

    def migrate_all(self, batch_size: int = 100) -> None:
        print("\n[Step 1] ProjectWorks Migration (OrderMaster → ProjectWorks)")
        rows = self.fetch_old_orders()
        if not rows:
            print("  No OrderMasters found.")
            return

        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            print(f"  Batch {i // batch_size + 1}: records {i + 1}–{i + len(batch)}")
            for row in batch:
                self.migrate_one(row)

        print(
            f"  Done: {self.stats['migrated']} migrated, "
            f"{self.stats['skipped']} skipped, "
            f"{self.stats['failed']} failed"
        )
