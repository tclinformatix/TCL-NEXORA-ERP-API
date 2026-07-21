"""
Stock-movement cascade tests — Transfer / Adjustment / Opening + bin dimension
==============================================================================
These services were migrated to the shared `StockMovementService` (apply_in /
apply_out). The tests drive each stock service directly (no signatory/journal) and
assert the ledger rows + `WarehouseStockBalance` land correctly, mirroring the
Material Issue cascade test. A final test proves the new nullable `bin` dimension
keys balances independently of the un-binned default bucket.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item,
)
from inventory_management.warehouse_management.models import Warehouse, BinLocation
from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockStatus, StockMovementType,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.stock_transfer.models import StockTransfer, StockTransferLineItem
from inventory_management.stock_transfer.utils.stock_transfer_stock_service import (
    StockTransferStockService,
)
from inventory_management.stock_adjustment.models import (
    StockAdjustment, StockAdjustmentLineItem, AdjustmentDirection,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_stock_service import (
    StockAdjustmentStockService,
)
from inventory_management.opening_stock.models import OpeningStock, OpeningStockLineItem
from inventory_management.opening_stock.utils.opening_stock_stock_service import (
    OpeningStockStockService,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# Models validate dates against timezone.now().date() (UTC). date.today() is the
# LOCAL date, and TIME_ZONE is Asia/Dhaka (UTC+6) — so every evening local time it
# runs a day ahead of UTC and 'cannot be in the future' validation fails.
TODAY = timezone.now().date()


class MovementBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="MOV1", company_name="Movement Co", company_short_name="MOV",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="MOVUSR1", company_reference_id="MOV1",
            employee_full_name="Mover", employee_status="active",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="MOV-CAT", name="Mov Cat",
        )
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Mov Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="MOV-SKU", sub_category=cls.sub,
            name="Mov Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.wh = Warehouse.objects.create(code="MOV-WH1", name="Mov WH1")
        cls.wh2 = Warehouse.objects.create(code="MOV-WH2", name="Mov WH2")

    def _seed(self, warehouse, qty="100.000", avg="500.000", bin=None):
        qty, avg = Decimal(qty), Decimal(avg)
        return WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=warehouse, bin=bin,
            stock_status=StockStatus.AVAILABLE, quantity=qty,
            total_value=qty * avg, average_unit_cost=avg,
        )

    def _avail(self, warehouse, bin=None):
        return WarehouseStockBalance.objects.get(
            item=self.item, warehouse=warehouse, bin=bin, stock_status=StockStatus.AVAILABLE)


class TestStockTransferCascade(MovementBase):

    def _make_transfer(self, qty="30.000"):
        t = StockTransfer(
            company=self.company, source_warehouse=self.wh, destination_warehouse=self.wh2,
            transfer_date=TODAY, transferred_by=self.employee, created_by=self.employee,
        )
        t.save()
        StockTransferLineItem(
            stock_transfer=t, line_no=1, item=self.item, quantity=Decimal(qty),
            created_by=self.employee,
        ).save()
        return t

    def test_transfer_moves_value_between_warehouses(self):
        self._seed(self.wh, "100.000", "500.000")
        t = self._make_transfer("30.000")
        StockTransferStockService().post_transfer(t, self.employee)

        self.assertEqual(self._avail(self.wh).quantity, Decimal("70.000"))
        dst = self._avail(self.wh2)
        self.assertEqual(dst.quantity, Decimal("30.000"))
        self.assertEqual(dst.total_value, Decimal("15000.000"))
        self.assertTrue(InventoryStockLedger.objects.filter(
            stock_transfer=t, movement_type=StockMovementType.INTERNAL_TRANSFER_OUT).exists())
        self.assertTrue(InventoryStockLedger.objects.filter(
            stock_transfer=t, movement_type=StockMovementType.INTERNAL_TRANSFER_IN).exists())

    def test_transfer_reversal_restores_source(self):
        self._seed(self.wh, "100.000", "500.000")
        t = self._make_transfer("30.000")
        svc = StockTransferStockService()
        svc.post_transfer(t, self.employee)
        svc.post_reversal(t, self.employee)
        self.assertEqual(self._avail(self.wh).quantity, Decimal("100.000"))
        self.assertEqual(self._avail(self.wh2).quantity, Decimal("0.000"))


class TestStockAdjustmentCascade(MovementBase):

    def _make_adjustment(self, direction, qty, unit_cost="0"):
        a = StockAdjustment(
            company=self.company, warehouse=self.wh, adjustment_date=TODAY,
            reason="test", created_by=self.employee,
        )
        a.save()
        StockAdjustmentLineItem(
            stock_adjustment=a, line_no=1, item=self.item, direction=direction,
            quantity=Decimal(qty), unit_cost=Decimal(unit_cost), created_by=self.employee,
        ).save()
        return a

    def test_write_on_adds_stock(self):
        a = self._make_adjustment(AdjustmentDirection.IN, "10.000", "400.000")
        StockAdjustmentStockService().post_adjustment(a, self.employee)
        bal = self._avail(self.wh)
        self.assertEqual(bal.quantity, Decimal("10.000"))
        self.assertEqual(bal.total_value, Decimal("4000.000"))
        self.assertTrue(InventoryStockLedger.objects.filter(
            stock_adjustment=a, movement_type=StockMovementType.ADJUSTMENT_IN).exists())

    def test_write_off_removes_stock_at_wavg(self):
        self._seed(self.wh, "100.000", "500.000")
        a = self._make_adjustment(AdjustmentDirection.OUT, "20.000")
        StockAdjustmentStockService().post_adjustment(a, self.employee)
        self.assertEqual(self._avail(self.wh).quantity, Decimal("80.000"))
        line = a.line_items.first()
        self.assertEqual(line.unit_cost, Decimal("500.000000"))


class TestOpeningStockCascade(MovementBase):

    def test_opening_loads_available(self):
        o = OpeningStock(
            company=self.company, warehouse=self.wh, opening_date=TODAY,
            created_by=self.employee,
        )
        o.save()
        OpeningStockLineItem(
            opening_stock=o, line_no=1, item=self.item,
            quantity=Decimal("50.000"), unit_cost=Decimal("300.000"), created_by=self.employee,
        ).save()
        OpeningStockStockService().post_opening(o, self.employee)
        bal = self._avail(self.wh)
        self.assertEqual(bal.quantity, Decimal("50.000"))
        self.assertEqual(bal.total_value, Decimal("15000.000"))
        self.assertEqual(bal.average_unit_cost, Decimal("300.000000"))
        self.assertTrue(InventoryStockLedger.objects.filter(
            opening_stock=o, movement_type=StockMovementType.OPENING_STOCK).exists())


class TestBinDimension(MovementBase):

    def test_bin_keys_balance_independently(self):
        """A movement into a bin creates a balance distinct from the un-binned default."""
        bin_a = BinLocation.objects.create(warehouse=self.wh, code="MOV-WH1-A", name="Aisle A")
        movement = StockMovementService()

        # Default (un-binned) bucket.
        movement.apply_in(
            company=self.company, item=self.item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("100.000"),
        )
        # Bin A bucket — same item/warehouse/status, different bin.
        movement.apply_in(
            company=self.company, item=self.item, warehouse=self.wh, bin=bin_a,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("4.000"), unit_cost=Decimal("100.000"),
        )

        self.assertEqual(self._avail(self.wh).quantity, Decimal("10.000"))          # default
        self.assertEqual(self._avail(self.wh, bin=bin_a).quantity, Decimal("4.000"))  # bin A

        # Withdrawing from bin A only touches bin A.
        movement.apply_out(
            company=self.company, item=self.item, warehouse=self.wh, bin=bin_a,
            movement_type=StockMovementType.MATERIAL_ISSUE_OUT, date=TODAY,
            quantity=Decimal("1.000"),
        )
        self.assertEqual(self._avail(self.wh, bin=bin_a).quantity, Decimal("3.000"))
        self.assertEqual(self._avail(self.wh).quantity, Decimal("10.000"))
