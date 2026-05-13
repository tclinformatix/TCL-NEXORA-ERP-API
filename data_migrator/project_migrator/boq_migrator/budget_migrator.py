"""
Budget Migrator
Migrates Erp.FinishProductBOM → BOQBudgetingHeader + BOQBudgetVersion + BOQBudgetingLine
(Step 3 of BOQ pipeline)

Per BOQHeaderLineItem (grouped from FinishProductBOM via OrderDetailId):
  BOQBudgetingHeader  : one per BOQHeaderLineItem
    boq_header_line   = the corresponding BOQHeaderLineItem (NOT NULL in DB)
    title             = 'Budget for {line_item.description}'[:100]
    status            = 'draft'
    created_by        = DEFAULT_BUDGET_EMPLOYEE_ID from config (fallback: first employee)

  BOQBudgetVersion    : one per BOQBudgetingHeader, version_no=1, status='draft'

  BOQBudgetingLine    : one per FinishProductBOM record
    boq_item          = resolved from RProductFK via inventory_mappings['items']
    unit              = resolved from UnitId (on Erp.Product) via inventory_mappings['units']
    planned_quantity  = FinishProductBOM.RequiredQuantity
    planned_rate      = FinishProductBOM.UnitPrice
    planned_cost      = planned_quantity × planned_rate
    consumption       = 0  (Comsumption column does not exist on FinishProductBOM;
                            the old typo'd column is absent from the table schema)

NOTE on SQL: UnitId is NOT a column on FinishProductBOM — it lives on Erp.Product.
We JOIN Erp.Product to retrieve p.UnitId.  Comsumption is similarly absent from
FinishProductBOM and is not selected; consumption defaults to Decimal('0').
"""
import json
import uuid as _uuid_mod
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from ...config import DataMigratorConfiguration
from .boq_migration_mapper import BOQMigrationMapper


class BudgetMigrator:
    def __init__(self, old_cursor, mapper: BOQMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = defaultdict(int)
        self._inventory_map = self._load_inventory_map()
        self._default_employee = None
        self._version_cache: dict = {}  # str(budget_header_pk) → version_pk

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_inventory_map(self) -> dict:
        path = Path(self.config.MAPPING_FOLDER_PATH) / self.config.INVENTORY_MAPPING_FILE
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return {}

    def _get_employee(self):
        if self._default_employee is not None:
            return self._default_employee
        from snapshot.models import EmployeeModelSnapshot
        default_id = getattr(self.config, 'DEFAULT_BUDGET_EMPLOYEE_ID', None)
        if default_id:
            try:
                self._default_employee = EmployeeModelSnapshot.objects.get(employee_id=default_id)
                return self._default_employee
            except EmployeeModelSnapshot.DoesNotExist:
                pass
        # Fallback: first available employee
        self._default_employee = EmployeeModelSnapshot.objects.first()
        return self._default_employee

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------

    def fetch_bom_records(self) -> list:
        """Fetch FinishProductBOM records filtered to company via OrderMaster.

        UnitId lives on Erp.Product (not on FinishProductBOM itself), so we
        JOIN the product table and pull p.UnitId explicitly.
        Comsumption does not exist as a column on FinishProductBOM; it is
        omitted from the SELECT and defaults to 0 in Python.
        """
        table_bom  = self.config.OLD_DB_TABLES['finish_product_bom']
        table_prod = self.config.OLD_DB_TABLES['product']
        table_od   = self.config.OLD_DB_TABLES['order_detail']
        table_om   = self.config.OLD_DB_TABLES['order_master']
        sql = f"""
            SELECT b.ID, b.OrderDetailId, b.RProductFK,
                   b.RequiredQuantity, b.UnitPrice, b.CreatedDate,
                   p.UnitId
            FROM {table_bom} b
            JOIN {table_prod} p  ON b.RProductFK  = p.ProductId
            JOIN {table_od}   od ON b.OrderDetailId = od.OrderDetailId
            JOIN {table_om}   om ON od.OrderMasterId = om.OrderMasterId
            WHERE om.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY b.ID
        """
        self.old_cursor.execute(sql)
        cols = [c[0] for c in self.old_cursor.description]
        rows = [dict(zip(cols, row)) for row in self.old_cursor.fetchall()]
        self.stats['total_bom'] = len(rows)
        print(f"  [Budget] Found {len(rows)} FinishProductBOM records")
        return rows

    # ------------------------------------------------------------------
    # Budget header
    # ------------------------------------------------------------------

    def _get_or_create_budget_header(self, boq_line_item_pk: int, line_item):
        from project_management.budgeting_and_estimation.models import BOQBudgetingHeader

        # Check mapper cache (keyed by boq_line_item_pk)
        if self.mapper.has_budget_header(boq_line_item_pk):
            uuid_str = self.mapper.get_budget_header_uuid(boq_line_item_pk)
            try:
                bh = BOQBudgetingHeader.objects.get(pk=_uuid_mod.UUID(uuid_str))
                print(f"    Skip LineItem {boq_line_item_pk}: BudgetHeader already mapped → {uuid_str}")
                return bh
            except BOQBudgetingHeader.DoesNotExist:
                pass

        title = f"Budget for {line_item.description}"[:100]

        # Idempotency: check DB by boq_header_line FK
        existing = BOQBudgetingHeader.objects.filter(boq_header_line=line_item).first()
        if existing:
            self.mapper.add_budget_header(boq_line_item_pk, str(existing.pk))
            self.stats['budget_headers_skipped'] += 1
            print(f"    Skip LineItem {boq_line_item_pk}: BudgetHeader exists in DB → {existing.pk}")
            return existing

        employee = self._get_employee()
        if not employee:
            print(f"    Budget ERROR: no employee available for created_by")
            return None

        bh = BOQBudgetingHeader.objects.create(
            boq_header_line=line_item,
            title=title,
            status='draft',
            created_by=employee,
        )
        self.mapper.add_budget_header(boq_line_item_pk, str(bh.pk))
        self.stats['budget_headers_created'] += 1
        print(f"    LineItem {boq_line_item_pk} → BudgetHeader {bh.pk}")
        return bh

    # ------------------------------------------------------------------
    # Budget version
    # ------------------------------------------------------------------

    def _get_or_create_version(self, budget_header):
        from project_management.budgeting_and_estimation.models import BOQBudgetVersion

        cache_key = str(budget_header.pk)
        if cache_key in self._version_cache:
            try:
                return BOQBudgetVersion.objects.get(pk=self._version_cache[cache_key])
            except BOQBudgetVersion.DoesNotExist:
                pass

        existing = BOQBudgetVersion.objects.filter(
            budget_header=budget_header, version_no=1
        ).first()
        if existing:
            self._version_cache[cache_key] = existing.pk
            return existing

        employee = self._get_employee()
        if not employee:
            return None

        ver = BOQBudgetVersion.objects.create(
            budget_header=budget_header,
            version_no=1,
            version_status='draft',
            description='Initial budget version',
            created_by=employee,
        )
        self._version_cache[cache_key] = ver.pk
        self.stats['budget_versions_created'] += 1
        return ver

    # ------------------------------------------------------------------
    # Budget lines
    # ------------------------------------------------------------------

    def _migrate_budget_lines(self, budget_header, version, bom_records: list) -> None:
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine
        from inventory_management.models import Item, UnitOfMeasure

        items_map = self._inventory_map.get('items', {})
        units_map = self._inventory_map.get('units', {})

        for bom in bom_records:
            bom_id = bom['ID']
            if self.mapper.has_budget_line(bom_id):
                self.stats['lines_skipped'] += 1
                print(f"      Skip BOM {bom_id}: already mapped")
                continue

            try:
                product_id = str(bom.get('RProductFK', ''))
                item_uuid_str = items_map.get(product_id)
                if not item_uuid_str:
                    print(f"      Skip BOM {bom_id}: no item mapping for product {product_id}")
                    self.stats['lines_failed'] += 1
                    self.stats['no_item'] += 1
                    continue

                unit_id = str(bom.get('UnitId', ''))
                unit_uuid_str = units_map.get(unit_id)
                if not unit_uuid_str:
                    print(f"      Skip BOM {bom_id}: no unit mapping for unit {unit_id}")
                    self.stats['lines_failed'] += 1
                    self.stats['no_unit'] += 1
                    continue

                item = Item.objects.get(pk=_uuid_mod.UUID(item_uuid_str))
                unit = UnitOfMeasure.objects.get(pk=_uuid_mod.UUID(unit_uuid_str))

                qty  = Decimal(str(bom.get('RequiredQuantity') or 0))
                rate = Decimal(str(bom.get('UnitPrice') or 0))
                cost = qty * rate
                # Comsumption column absent from FinishProductBOM; default to 0
                consumption = Decimal('0')

                bl = BOQBudgetingLine.objects.create(
                    boq_budgeting_header=budget_header,
                    version_id=version,
                    boq_item=item,
                    planned_quantity=qty,
                    unit=unit,
                    planned_rate=rate,
                    planned_cost=cost,
                    consumption=consumption,
                )
                self.mapper.add_budget_line(bom_id, str(bl.pk))
                self.stats['lines_migrated'] += 1
                print(f"      BOM {bom_id} → BudgetLine {bl.pk} (product={product_id}, unit={unit_id})")

            except Exception as exc:
                print(f"      BudgetLine ERROR BOM {bom_id}: {exc}")
                self.stats['lines_failed'] += 1
                if not self.config.CONTINUE_ON_ERROR:
                    raise

    # ------------------------------------------------------------------
    # Migrate all
    # ------------------------------------------------------------------

    def migrate_all(self, batch_size: int = 100) -> None:
        print("\n[Step 3] Budget Migration (FinishProductBOM → BOQBudgetingHeader + BOQBudgetVersion + BOQBudgetingLine)")
        bom_records = self.fetch_bom_records()
        if not bom_records:
            print("  No FinishProductBOM records found.")
            return

        # Group BOM records by BOQHeaderLineItem pk (OrderDetailId → line_item_pk)
        # One BOQBudgetingHeader is created per BOQHeaderLineItem (boq_header_line NOT NULL)
        from project_management.boq_management.models import BOQHeaderLineItem

        by_line_item: dict = defaultdict(list)
        line_item_objs: dict = {}  # line_pk → BOQHeaderLineItem (cached to avoid repeat lookups)

        for bom in bom_records:
            detail_id = bom['OrderDetailId']
            line_pk = self.mapper.get_boq_line_item_pk(detail_id)
            if line_pk is None:
                print(f"    Skip BOM {bom['ID']}: no BOQLineItem mapping for OrderDetail {detail_id}")
                self.stats['lines_failed'] += 1
                self.stats['no_boq_line_item'] += 1
                continue
            if line_pk not in line_item_objs:
                try:
                    line_item_objs[line_pk] = BOQHeaderLineItem.objects.get(pk=line_pk)
                except BOQHeaderLineItem.DoesNotExist:
                    print(f"    Skip BOM {bom['ID']}: BOQHeaderLineItem pk={line_pk} not found in DB")
                    self.stats['lines_failed'] += 1
                    continue
            by_line_item[line_pk].append(bom)

        line_item_pks = list(by_line_item.keys())
        print(f"  Grouped into {len(line_item_pks)} BOQ line items")

        for i in range(0, len(line_item_pks), batch_size):
            batch = line_item_pks[i:i + batch_size]
            print(f"  Batch {i // batch_size + 1}: line items {i + 1}–{i + len(batch)}")
            for line_pk in batch:
                line_item = line_item_objs[line_pk]
                budget_header = self._get_or_create_budget_header(line_pk, line_item)
                if not budget_header:
                    self.stats['lines_failed'] += len(by_line_item[line_pk])
                    continue
                version = self._get_or_create_version(budget_header)
                if not version:
                    self.stats['lines_failed'] += len(by_line_item[line_pk])
                    continue
                self._migrate_budget_lines(budget_header, version, by_line_item[line_pk])

        print(
            f"  Done: headers {self.stats['budget_headers_created']} created / "
            f"{self.stats['budget_headers_skipped']} skipped | "
            f"versions {self.stats['budget_versions_created']} created | "
            f"lines {self.stats['lines_migrated']} migrated / "
            f"{self.stats['lines_skipped']} skipped / {self.stats['lines_failed']} failed"
        )
