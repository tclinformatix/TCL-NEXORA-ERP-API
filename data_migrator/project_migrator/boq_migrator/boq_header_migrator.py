"""
BOQ Header Migrator
Migrates Erp.OrderMaster → BOQHeader  and  Erp.OrderDetail → BOQHeaderLineItem
(Step 2 of BOQ pipeline)

BOQHeader:
  code          = OrderMaster.OrderNo[:50]     (unique, provided to bypass auto-gen)
  project       = resolved from CostCenterId via project_migration_mappings.json
  project_work  = resolved from project_works mapper (must run Step 1 first)
  title         = OrderMaster.CustomerPONo or 'BOQ {OrderMasterId}'
  version       = 1
  status        = 'draft'

BOQHeaderLineItem  (one per OrderDetail under the same OrderMaster):
  code          = 'MIG-{OrderMasterId}-{OrderDetailId}'  (deterministic, unique)
  description   = OrderDetail.BOQItemName
  unit          = resolved from UnitId via inventory_mappings.json
  quantity      = OrderDetail.Qty
  rate          = OrderDetail.UnitPrice
  estimated_cost = OrderDetail.Amount or (Qty × UnitPrice)
"""
import json
import uuid as _uuid_mod
from collections import defaultdict
from pathlib import Path

from ...config import DataMigratorConfiguration
from .boq_migration_mapper import BOQMigrationMapper


class BOQHeaderMigrator:
    def __init__(self, old_cursor, mapper: BOQMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = defaultdict(int)
        self._project_code_map = self._load_project_code_map()
        self._inventory_map = self._load_inventory_map()
        self._default_unit = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_project_code_map(self) -> dict:
        path = Path(self.config.MAPPING_FOLDER_PATH) / self.config.PROJECT_CODE_COMPAT_FILE
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return {}

    def _load_inventory_map(self) -> dict:
        path = Path(self.config.MAPPING_FOLDER_PATH) / self.config.INVENTORY_MAPPING_FILE
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return {}

    def _get_unit(self, old_unit_id):
        from inventory_management.models import UnitOfMeasure
        if old_unit_id:
            uuid_str = self._inventory_map.get('units', {}).get(str(old_unit_id))
            if uuid_str:
                try:
                    return UnitOfMeasure.objects.get(pk=_uuid_mod.UUID(uuid_str))
                except UnitOfMeasure.DoesNotExist:
                    pass
        # Fallback: any available unit
        if not self._default_unit:
            self._default_unit = UnitOfMeasure.objects.first()
        return self._default_unit

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_order_details(self) -> list:
        """Fetch all OrderDetails joined with their OrderMaster (company-filtered)."""
        table_om = self.config.OLD_DB_TABLES['order_master']
        table_od = self.config.OLD_DB_TABLES['order_detail']
        sql = f"""
            SELECT od.OrderDetailId, od.OrderMasterId, od.BOQItemName,
                   od.Qty, od.UnitPrice, od.Amount, od.UnitId,
                   om.OrderNo, om.CustomerPONo, om.CostCenterId, om.Status
            FROM {table_od} od
            JOIN {table_om} om ON od.OrderMasterId = om.OrderMasterId
            WHERE om.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY od.OrderMasterId, od.OrderDetailId
        """
        self.old_cursor.execute(sql)
        cols = [c[0] for c in self.old_cursor.description]
        rows = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]
        self.stats['total_details'] = len(rows)
        return rows

    # ------------------------------------------------------------------
    # Migrate header
    # ------------------------------------------------------------------

    def _migrate_header(self, order_master_id: int, rows: list):
        """Create/get BOQHeader for one OrderMaster. Returns pk int or None."""
        if self.mapper.has_boq_header(order_master_id):
            self.stats['headers_skipped'] += 1
            print(f"    Skip OM {order_master_id}: BOQHeader already mapped → pk={self.mapper.get_boq_header_pk(order_master_id)}")
            return self.mapper.get_boq_header_pk(order_master_id)

        first = rows[0]
        order_no = (first.get('OrderNo') or '').strip()
        if not order_no:
            print(f"    Skip OM {order_master_id}: OrderNo NULL/empty")
            self.stats['headers_failed'] += 1
            return None

        old_cc_id = first.get('CostCenterId')
        project_code = self._project_code_map.get(str(old_cc_id), '') if old_cc_id else ''
        if not project_code:
            print(f"    Skip OM {order_master_id}: CostCenter {old_cc_id} not mapped")
            self.stats['headers_failed'] += 1
            self.stats['no_project'] += 1
            return None

        project_work_id = self.mapper.get_project_work(order_master_id)
        if not project_work_id:
            print(f"    Skip OM {order_master_id}: no ProjectWork mapping (run Step 1 first)")
            self.stats['headers_failed'] += 1
            self.stats['no_project_work'] += 1
            return None

        boq_code = order_no[:50]
        boq_title = ((first.get('CustomerPONo') or '').strip() or f'BOQ {order_master_id}')[:100]

        try:
            from project_management.boq_management.models import BOQHeader
            from project_management.models import Project, ProjectWorks

            # Idempotency: check by unique code
            existing = BOQHeader.objects.filter(code=boq_code).first()
            if existing:
                self.mapper.add_boq_header(order_master_id, existing.pk)
                self.stats['headers_skipped'] += 1
                return existing.pk

            project_obj = Project.objects.get(project_code=project_code)
            work_obj = ProjectWorks.objects.get(project_work_id=project_work_id)

            header = BOQHeader(
                code=boq_code,
                project=project_obj,
                project_work=work_obj,
                title=boq_title,
                version=1,
                status='draft',
            )
            header.save()  # calls full_clean(): validates work.project == project

            self.mapper.add_boq_header(order_master_id, header.pk)
            self.stats['headers_migrated'] += 1
            print(f"    OM {order_master_id} → BOQHeader pk={header.pk} code='{boq_code}'")
            return header.pk

        except Exception as exc:
            print(f"    BOQHeader ERROR OM {order_master_id}: {exc}")
            self.stats['headers_failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    # ------------------------------------------------------------------
    # Migrate line items
    # ------------------------------------------------------------------

    def _migrate_line_items(self, header_pk: int, rows: list) -> None:
        from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem

        try:
            header_obj = BOQHeader.objects.get(pk=header_pk)
        except BOQHeader.DoesNotExist:
            print(f"    LineItems ERROR: BOQHeader pk={header_pk} not found")
            self.stats['items_failed'] += len(rows)
            return

        for row in rows:
            detail_id = row['OrderDetailId']
            if self.mapper.has_boq_line_item(detail_id):
                self.stats['items_skipped'] += 1
                print(f"      Skip OD {detail_id}: already mapped → pk={self.mapper.get_boq_line_item_pk(detail_id)}")
                continue

            try:
                code = f"MIG-{row['OrderMasterId']}-{detail_id}"

                # Idempotency: check by deterministic code
                existing = BOQHeaderLineItem.objects.filter(code=code).first()
                if existing:
                    self.mapper.add_boq_line_item(detail_id, existing.pk)
                    self.stats['items_skipped'] += 1
                    print(f"      Skip OD {detail_id}: LineItem exists in DB → pk={existing.pk}")
                    continue

                description = (row.get('BOQItemName') or '').strip() or f'Item {detail_id}'
                qty = row.get('Qty') or 0
                rate = row.get('UnitPrice') or 0
                amount = row.get('Amount') or 0
                estimated_cost = amount if amount else (float(qty) * float(rate))
                unit = self._get_unit(row.get('UnitId'))

                if not unit:
                    print(f"      Skip OD {detail_id}: no unit available")
                    self.stats['items_failed'] += 1
                    continue

                li = BOQHeaderLineItem(
                    boq_header=header_obj,
                    code=code,
                    description=description,
                    unit=unit,
                    quantity=qty,
                    rate=rate,
                    estimated_cost=estimated_cost,
                )
                li.save()  # no full_clean(); code provided → no auto-gen

                self.mapper.add_boq_line_item(detail_id, li.pk)
                self.stats['items_migrated'] += 1
                print(f"      OD {detail_id} → LineItem pk={li.pk} code='{code}'")

            except Exception as exc:
                print(f"      LineItem ERROR OD {detail_id}: {exc}")
                self.stats['items_failed'] += 1
                if not self.config.CONTINUE_ON_ERROR:
                    raise

    # ------------------------------------------------------------------
    # Migrate all
    # ------------------------------------------------------------------

    def migrate_all(self, batch_size: int = 100) -> None:
        print("\n[Step 2] BOQ Headers & Line Items (OrderMaster → BOQHeader + OrderDetail → BOQHeaderLineItem)")
        rows = self.fetch_order_details()
        if not rows:
            print("  No OrderDetails found.")
            return

        # Group by OrderMasterId
        grouped: dict = defaultdict(list)
        for row in rows:
            grouped[row['OrderMasterId']].append(row)

        order_master_ids = list(grouped.keys())
        print(f"  {len(order_master_ids)} OrderMasters, {len(rows)} OrderDetails")

        for i in range(0, len(order_master_ids), batch_size):
            batch_ids = order_master_ids[i:i + batch_size]
            print(f"  Batch {i // batch_size + 1}: OM {i + 1}–{i + len(batch_ids)}")
            for om_id in batch_ids:
                detail_rows = grouped[om_id]
                header_pk = self._migrate_header(om_id, detail_rows)
                if header_pk is not None:
                    self._migrate_line_items(header_pk, detail_rows)

        print(
            f"  Done: headers {self.stats['headers_migrated']} migrated / "
            f"{self.stats['headers_skipped']} skipped / {self.stats['headers_failed']} failed | "
            f"items {self.stats['items_migrated']} migrated / "
            f"{self.stats['items_skipped']} skipped / {self.stats['items_failed']} failed"
        )
