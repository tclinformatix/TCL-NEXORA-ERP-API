"""
Requisition Migrator
Migrates KGeCom Erp.Requisition + Erp.RequisitionItemDetail
→ requisition_management.Requisition + RequisitionLineItem

Two requisition types are handled in a single pass:
  BOQ requisition    : any line with FinishProductBOMId != 0
                       → requisition_item_type = 'BUDGETED_BOQ_ITEMS'
                       → project_work resolved via FinishProductBOMId → OrderMasterId
                       → BOQBudgetingLine.consumption updated for APPROVED reqs
  General requisition: FinishProductBOMId == 0 on all lines (or RequisitionType == 2)
                       → requisition_item_type = 'GENERAL_ITEMS'
                       → no budget consumption update

External mapping lookups (all read-only):
  project_mappings.json    : cost_centers  → {project_code, cost_center_uuid}
  inventory_mappings.json  : warehouses    → warehouse_uuid
                             items         → item_uuid
                             units         → unit_uuid
  boq_mappings.json        : project_works → project_work_id   (old_order_master_id)
                             budget_lines  → budget_line_uuid  (old_bom_id)

Status mapping  (old ApprovalStatus → new requisition_status):
  0 → SUBMITTED    1 → APPROVED    2 → REJECTED   (else SUBMITTED)
"""
import json
import uuid as _uuid_mod
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from ...config import DataMigratorConfiguration
from .requisition_migration_mapper import RequisitionMigrationMapper

_APPROVAL_STATUS_MAP = {0: 'SUBMITTED', 1: 'APPROVED', 2: 'REJECTED'}


class RequisitionMigrator:
    def __init__(
        self,
        old_cursor,
        mapper: RequisitionMigrationMapper,
        config: DataMigratorConfiguration,
    ):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = defaultdict(int)

        # External lookup dicts (loaded once)
        self._project_map: dict = {}    # old_cc_id → {project_code, cost_center_uuid}
        self._warehouse_map: dict = {}  # old_stock_info_id → warehouse_uuid_str
        self._item_map: dict = {}       # old_product_id → item_uuid_str
        self._unit_map: dict = {}       # old_unit_id → unit_uuid_str
        self._pw_map: dict = {}         # old_order_master_id → project_work_id
        self._budget_line_map: dict = {}  # old_bom_id → budget_line_uuid_str

        # BOM → OrderMaster cache (pre-fetched)
        self._bom_to_om: dict = {}      # bom_id → order_master_id

        self._load_external_maps()
        
        self.unregistered_employee_ids=()

    # ------------------------------------------------------------------
    # External map loaders
    # ------------------------------------------------------------------

    def _load_external_maps(self) -> None:
        base = Path(self.config.MAPPING_FOLDER_PATH)

        # Project mappings: cost_centers  { old_id: {project_code, cost_center_uuid} }
        proj_path = base / self.config.PROJECT_MAPPING_FILE
        if proj_path.exists():
            try:
                data = json.loads(proj_path.read_text())
                self._project_map = data.get('cost_centers', {})
                print(f"  [Req] Loaded {len(self._project_map)} cost-center mappings")
            except Exception as exc:
                print(f"  [Req] Warning: could not load project_mappings: {exc}")
        else:
            print(f"  [Req] Warning: {proj_path} not found")

        # Inventory mappings: warehouses, items, units
        inv_path = base / self.config.INVENTORY_MAPPING_FILE
        if inv_path.exists():
            try:
                data = json.loads(inv_path.read_text())
                self._warehouse_map = data.get('warehouses', {})
                self._item_map = data.get('items', {})
                self._unit_map = data.get('units', {})
                print(f"  [Req] Loaded {len(self._warehouse_map)} warehouses, "
                      f"{len(self._item_map)} items, {len(self._unit_map)} units")
            except Exception as exc:
                print(f"  [Req] Warning: could not load inventory_mappings: {exc}")
        else:
            print(f"  [Req] Warning: {inv_path} not found")

        # BOQ mappings: project_works, budget_lines
        boq_path = base / self.config.BOQ_MAPPING_FILE
        if boq_path.exists():
            try:
                data = json.loads(boq_path.read_text())
                self._pw_map = data.get('project_works', {})
                self._budget_line_map = data.get('budget_lines', {})
                print(f"  [Req] Loaded {len(self._pw_map)} project_works, "
                      f"{len(self._budget_line_map)} budget_lines")
            except Exception as exc:
                print(f"  [Req] Warning: could not load boq_mappings: {exc}")
        else:
            print(f"  [Req] Warning: {boq_path} not found")

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_requisitions_with_items(self) -> dict:
        """
        Fetch all active requisitions with their line items in one query.
        Returns dict: requisition_id → {'header': row, 'items': [row, ...]}
        UnitId is obtained via LEFT JOIN to Product (same lesson as budget_migrator).
        """
        table_req = self.config.OLD_DB_TABLES['requisition']
        table_det = self.config.OLD_DB_TABLES['requisition_item_detail']
        table_prod = self.config.OLD_DB_TABLES['product']

        sql = f"""
            SELECT
                req.RequisitionId, req.RequisitionNo, req.CostCenterId,
                req.FromRequisitionId, req.ToRequisitionId,
                req.RequisitionDate, req.ApprovalStatus, req.RequisitionType,
                req.Description,
                req.RequisitionBy, req.CreatedBy, req.ModifyBy, req.DeliveredBy,
                req.CreatedDate, req.ModifyDate,
                det.ReqItemDetailId, det.RProductId, det.RQty, det.RUnitPrice,
                det.FinishProductBOMId,
                det.CreatedDate AS LineCreatedDate,
                p.UnitId AS ProductUnitId
            FROM {table_req} req
            INNER JOIN {table_det} det ON req.RequisitionId = det.RequisitionId
            LEFT JOIN {table_prod} p ON det.RProductId = p.ProductId
            WHERE req.IsActive = 1
              AND det.IsActive = 1
              AND req.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY req.RequisitionId, det.ReqItemDetailId
        """
        self.old_cursor.execute(sql)
        cols = [c[0] for c in self.old_cursor.description]
        rows = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]

        # Group by requisition
        grouped: dict = {}
        for row in rows:
            rid = row['RequisitionId']
            if rid not in grouped:
                grouped[rid] = {'header': row, 'items': []}
            grouped[rid]['items'].append(row)

        total_items = sum(len(v['items']) for v in grouped.values())
        self.stats['total_requisitions'] = len(grouped)
        self.stats['total_line_items'] = total_items
        print(f"  [Req] Found {len(grouped)} requisitions, {total_items} line items")
        return grouped

    def _prefetch_bom_to_order_master(self) -> None:
        """Pre-fetch FinishProductBOMId → OrderMasterId for the whole company."""
        table_bom = self.config.OLD_DB_TABLES['finish_product_bom']
        table_od = self.config.OLD_DB_TABLES['order_detail']
        table_om = self.config.OLD_DB_TABLES['order_master']
        sql = f"""
            SELECT f.ID AS BomId, om.OrderMasterId
            FROM {table_bom} f
            JOIN {table_od} od ON od.OrderDetailId = f.OrderDetailId
            JOIN {table_om} om ON om.OrderMasterId = od.OrderMasterId
            WHERE om.CompanyId = {self.config.COMPANY_ID_OLD}
        """
        self.old_cursor.execute(sql)
        for bom_id, om_id in self.old_cursor.fetchall():
            self._bom_to_om[int(bom_id)] = int(om_id)
        print(f"  [Req] Pre-fetched {len(self._bom_to_om)} BOM→OrderMaster links")

    # ------------------------------------------------------------------
    # Resolve helpers
    # ------------------------------------------------------------------

    def _resolve_employee(self, employee_id) -> object | None:
        if not employee_id:
            return None
        from snapshot.models import EmployeeModelSnapshot
        emp_id_str = str(employee_id).strip()
        try:
            return EmployeeModelSnapshot.objects.get(employee_id=emp_id_str)
        except EmployeeModelSnapshot.DoesNotExist:
            # Try with prefix if it's a bare number
            prefixed = f"{self.config.EMPLOYEE_ID_PREFIX}{emp_id_str}"
            try:
                return EmployeeModelSnapshot.objects.get(employee_id=prefixed)
            except EmployeeModelSnapshot.DoesNotExist:
                employee_list=list(self.unregistered_employee_ids)
                employee_list.append(emp_id_str)
                self.unregistered_employee_ids=set(employee_list)
                return None

    # ------------------------------------------------------------------
    # Migrate one requisition header
    # ------------------------------------------------------------------

    def _migrate_header(self, req_id: int, header: dict):
        from requisition_management.models import Requisition
        from project_management.models import Project
        from cost_center.models import CostCenter
        from inventory_management.warehouse_management.models import Warehouse

        # Idempotency check
        if self.mapper.has_requisition(req_id):
            uuid_str = self.mapper.get_requisition_uuid(req_id)
            self.stats['req_skipped'] += 1
            print(f"    Skip Req {req_id}: already mapped → {uuid_str}")
            return uuid_str

        # Resolve project + cost center
        cc_id = header.get('CostCenterId')
        cc_entry = self._project_map.get(str(cc_id)) if cc_id else None
        if not cc_entry:
            print(f"    Skip Req {req_id}: CostCenter {cc_id} not mapped")
            self.stats['req_failed'] += 1
            self.stats['no_project'] += 1
            return None

        project_code = cc_entry.get('project_code')
        cc_uuid_str = cc_entry.get('cost_center_uuid')

        # Resolve warehouses (FromRequisitionId / ToRequisitionId are StockInfo IDs)
        from_wh_id = header.get('FromRequisitionId')
        to_wh_id = header.get('ToRequisitionId')
        from_wh_uuid_str = self._warehouse_map.get(str(from_wh_id)) if from_wh_id else None
        to_wh_uuid_str = self._warehouse_map.get(str(to_wh_id)) if to_wh_id else None

        if not from_wh_uuid_str:
            print(f"    Skip Req {req_id}: from_warehouse {from_wh_id} not mapped")
            self.stats['req_failed'] += 1
            self.stats['no_from_warehouse'] += 1
            return None

        if not to_wh_uuid_str:
            print(f"    Skip Req {req_id}: to_warehouse {to_wh_id} not mapped")
            self.stats['req_failed'] += 1
            self.stats['no_to_warehouse'] += 1
            return None

        # Resolve employees
        requested_by = self._resolve_employee(header.get('RequisitionBy'))
        created_by_emp = self._resolve_employee(header.get('CreatedBy'))
        last_updated_by = self._resolve_employee(header.get('ModifyBy'))

        if not requested_by or not created_by_emp:
            print(f"    Skip Req {req_id}: required employee not found "
                  f"(RequisitionBy={header.get('RequisitionBy')}, "
                  f"CreatedBy={header.get('CreatedBy')})")
            
            self.stats['req_failed'] += 1
            self.stats['no_employee'] += 1
            return None

        # DB idempotency: check by requisition_no
        req_no = (header.get('RequisitionNo') or '').strip()[:100]
        try:
            existing = Requisition.objects.filter(requisition_no=req_no).first()
            if existing:
                self.mapper.add_requisition(req_id, str(existing.pk))
                self.stats['req_skipped'] += 1
                print(f"    Skip Req {req_id}: requisition_no '{req_no}' exists → {existing.pk}")
                return str(existing.pk)
        except Exception:
            pass

        try:
            project_obj = Project.objects.get(project_code=project_code)
            cc_obj = CostCenter.objects.get(pk=_uuid_mod.UUID(cc_uuid_str)) if cc_uuid_str else None
            from_wh = Warehouse.objects.get(pk=_uuid_mod.UUID(from_wh_uuid_str))
            to_wh = Warehouse.objects.get(pk=_uuid_mod.UUID(to_wh_uuid_str))

            approval = header.get('ApprovalStatus', 0)
            req_status = _APPROVAL_STATUS_MAP.get(approval, 'SUBMITTED')
            created_at=header.get('CreatedDate')
            submitted_at = header.get('RequisitionDate') if req_status != 'DRAFT' else None

            req = Requisition(
                requisition_no=req_no,
                project=project_obj,
                cost_center=cc_obj,
                from_store=from_wh,
                to_store=to_wh,
                priority='MEDIUM',
                description=(header.get('Description') or '')[:500] or None,
                remarks=None,
                requested_by=requested_by,
                created_at=created_at,
                created_by=created_by_emp,
                last_updated_by=last_updated_by,
                requisition_status=req_status,
                submitted_by=requested_by if req_status != 'DRAFT' else None,
                submitted_at=submitted_at,
                final_approval_at=None,
                raised_for_purchase_order=False,
                total_amount=Decimal('0.0000'),
            )
            req.save()
            Requisition.objects.filter(pk=req.pk).update(created_at=created_at)

            self.mapper.add_requisition(req_id, str(req.pk))
            self.stats['req_migrated'] += 1
            print(f"    Req {req_id} → Requisition {req.pk} (no='{req_no}', status={req_status})")
            return str(req.pk)

        except Exception as exc:
            print(f"    Req ERROR {req_id}: {exc}")
            self.stats['req_failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    # ------------------------------------------------------------------
    # Migrate one line item
    # ------------------------------------------------------------------

    def _migrate_line_item(self, li: dict, req_uuid_str: str, line_no: int) -> bool:
        from requisition_management.models import Requisition, RequisitionLineItem
        from inventory_management.models import Item, UnitOfMeasure
        from project_management.models import ProjectWorks

        det_id = li['ReqItemDetailId']

        if self.mapper.has_line_item(det_id):
            self.stats['items_skipped'] += 1
            print(f"      Skip LI {det_id}: already mapped → {self.mapper.get_line_item_uuid(det_id)}")
            return True

        # Resolve item
        product_id = li.get('RProductId')
        item_uuid_str = self._item_map.get(str(product_id)) if product_id else None
        if not item_uuid_str:
            print(f"      Skip LI {det_id}: item {product_id} not mapped")
            self.stats['items_failed'] += 1
            self.stats['no_item'] += 1
            return False

        # Resolve unit (from Product.UnitId joined in the query)
        unit_id = li.get('ProductUnitId')
        unit_uuid_str = self._unit_map.get(str(unit_id)) if unit_id else None
        if not unit_uuid_str:
            print(f"      Skip LI {det_id}: unit {unit_id} not mapped")
            self.stats['items_failed'] += 1
            self.stats['no_unit'] += 1
            return False

        # Determine item type and optional project_work
        bom_id = li.get('FinishProductBOMId') or 0
        is_boq_line = int(bom_id) != 0
        project_work_obj = None
        # BOQ lines are budget-tracked; everything else is a free/general line.
        item_type = 'BUDGETED_BOQ_ITEMS' if is_boq_line else 'GENERAL_ITEMS'

        if is_boq_line:
            om_id = self._bom_to_om.get(int(bom_id))
            if om_id:
                pw_id = self._pw_map.get(str(om_id))
                if pw_id:
                    project_work_obj = ProjectWorks.objects.filter(
                        project_work_id=pw_id
                    ).first()
                    if not project_work_obj:
                        print(f"      Warn LI {det_id}: ProjectWork '{pw_id}' not in DB")
                        self.stats['no_project_work'] += 1
                else:
                    self.stats['no_project_work'] += 1
            else:
                self.stats['no_project_work'] += 1

        try:
            item = Item.objects.get(pk=_uuid_mod.UUID(item_uuid_str))
            unit = UnitOfMeasure.objects.get(pk=_uuid_mod.UUID(unit_uuid_str))
            req = Requisition.objects.get(pk=_uuid_mod.UUID(req_uuid_str))

            qty = Decimal(str(li.get('RQty') or 0))
            rate = Decimal(str(li.get('RUnitPrice') or 0))
            line_total = qty * rate

            li_obj = RequisitionLineItem(
                line_no=line_no,
                project_work=project_work_obj,
                requisition=req,
                requisition_item=item,
                requisition_item_type=item_type,
                requisition_quantity=qty,
                unit=unit,
                unit_price=rate,
                line_total=line_total,
                total_consumed_quantity_on_requisition_date=Decimal('0.0000'),
                remaining_quantity_on_requisition_date=Decimal('0.0000'),
                available_quantity=Decimal('0.0000'),
                ordered_quantity=Decimal('0.0000'),
                received_quantity=Decimal('0.0000'),
                order_status='NOT_ORDERED',
                receive_status='NOT_RECEIVED',
                requisition_remarks=None,
                specification=None,
            )
            print(f"Line total: {line_total}")
            li_obj.save()

            self.mapper.add_line_item(det_id, str(li_obj.pk))
            self.stats['items_migrated'] += 1
            print(f"      LI {det_id} → LineItem {li_obj.pk} ({item_type}, qty={qty})")
            return True

        except Exception as exc:
            print(f"      LI ERROR {det_id}: {exc}")
            self.stats['items_failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return False

    # ------------------------------------------------------------------
    # Update budget consumption
    # ------------------------------------------------------------------

    def _update_consumption(self, li: dict, req_id: int) -> None:
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine
        from django.db.models import F

        bom_id = li.get('FinishProductBOMId') or 0
        if int(bom_id) == 0:
            return

        budget_line_uuid_str = self._budget_line_map.get(str(bom_id))
        if not budget_line_uuid_str:
            print(f"      Warn: no budget_line mapping for BOM {bom_id} — skipping consumption update")
            self.stats['no_budget_line'] += 1
            return

        if self.mapper.has_consumption_update(budget_line_uuid_str, req_id):
            print(f"      Skip consumption update BOM {bom_id} Req {req_id}: already tracked")
            return

        qty = Decimal(str(li.get('RQty') or 0))
        if qty == 0:
            return

        try:
            BOQBudgetingLine.objects.filter(
                pk=_uuid_mod.UUID(budget_line_uuid_str)
            ).update(consumption=F('consumption') + qty)

            self.mapper.add_consumption_update(budget_line_uuid_str, req_id, qty)
            self.stats['consumption_updates'] += 1
            print(f"      Consumption BOM {bom_id}: +{qty} → BudgetLine {budget_line_uuid_str}")
        except Exception as exc:
            print(f"      Consumption ERROR BOM {bom_id}: {exc}")
            if not self.config.CONTINUE_ON_ERROR:
                raise

    # ------------------------------------------------------------------
    # Update requisition total
    # ------------------------------------------------------------------

    def _update_total(self, req_uuid_str: str) -> None:
        from requisition_management.models import Requisition, RequisitionLineItem
        from django.db.models import Sum
        try:
            req = Requisition.objects.get(pk=_uuid_mod.UUID(req_uuid_str))
            total = (
                RequisitionLineItem.objects.filter(requisition=req)
                .aggregate(s=Sum('line_total'))['s']
            ) or Decimal('0.0000')
            req.total_amount = total
            req.save(update_fields=['total_amount'])
        except Exception as exc:
            print(f"      Warn: could not update total for {req_uuid_str}: {exc}")

    # ------------------------------------------------------------------
    # Migrate all
    # ------------------------------------------------------------------

    def migrate_all(
        self,
        migrate_boq: bool = True,
        migrate_general: bool = True,
        batch_size: int = 100,
    ) -> None:
        print("\n[Req] Requisition Migration (Erp.Requisition → Requisition + RequisitionLineItem)")

        # Pre-fetch BOM→OrderMaster lookup
        self._prefetch_bom_to_order_master()

        grouped = self.fetch_requisitions_with_items()
        if not grouped:
            print("  No requisitions found.")
            return

        req_ids = list(grouped.keys())
        for i in range(0, len(req_ids), batch_size):
            batch = req_ids[i:i + batch_size]
            print(f"  Batch {i // batch_size + 1}: requisitions {i + 1}–{i + len(batch)}")

            for req_id in batch:
                entry = grouped[req_id]
                header = entry['header']
                items = entry['items']

                # Determine type: if any line has FinishProductBOMId != 0 → BOQ
                has_boq_line = any(int(li.get('FinishProductBOMId') or 0) != 0 for li in items)
                is_boq = has_boq_line
                is_general = not has_boq_line

                if is_boq and not migrate_boq:
                    continue
                if is_general and not migrate_general:
                    continue

                req_uuid_str = self._migrate_header(req_id, header)
                if not req_uuid_str:
                    self.stats['items_failed'] += len(items)
                    continue

                is_approved = int(header.get('ApprovalStatus', 0)) == 1

                for line_no, li in enumerate(items, 1):
                    success = self._migrate_line_item(li, req_uuid_str, line_no)
                    if success and is_boq and is_approved:
                        self._update_consumption(li, req_id)

                self._update_total(req_uuid_str)

        print(f"Unregistered Employee IDs: {self.unregistered_employee_ids}")
        print(
            f"  Done: reqs {self.stats['req_migrated']} migrated / "
            f"{self.stats['req_skipped']} skipped / {self.stats['req_failed']} failed | "
            f"items {self.stats['items_migrated']} migrated / "
            f"{self.stats['items_skipped']} skipped / {self.stats['items_failed']} failed | "
            f"consumption updates {self.stats['consumption_updates']}"
        )
