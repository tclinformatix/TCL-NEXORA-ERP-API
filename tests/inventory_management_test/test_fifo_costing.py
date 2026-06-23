"""
FIFO costing engine
===================
  - a FIFO item consumes its oldest cost layer first; the issue's unit cost is the
    quantity-weighted blend of the layers consumed, and remaining layers are decremented
  - a weighted-average item ignores layers and prices the issue at the running average
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item, ValuationMethods,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus, StockMovementType, StockCostLayer,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from snapshot.models import CompanyModelSnapShot

TODAY = date.today()
YESTERDAY = TODAY - timedelta(days=1)


class CostingBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="FIF1", company_name="Fifo Co", company_short_name="FIF",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(company=cls.company, code="FIF-CAT", name="Fifo Cat")
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Fifo Sub")
        cls.wh = Warehouse.objects.create(code="FIF-WH", name="Fifo WH")
        cls.movement = StockMovementService()

    def _item(self, sku, method):
        return Item.objects.create(
            company=self.company, sku=sku, sub_category=self.sub, name=sku,
            base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
            valuation_method_override=method,
        )

    def _bal(self, item):
        return WarehouseStockBalance.objects.get(
            item=item, warehouse=self.wh, bin=None, batch=None, stock_status=StockStatus.AVAILABLE)


class TestFIFO(CostingBase):

    def test_fifo_consumes_oldest_layer_first(self):
        item = self._item("FIFO-SKU", ValuationMethods.FIFO)
        # Two receipts: 10 @ 100 (yesterday), then 10 @ 200 (today).
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=YESTERDAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("100.000"))
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("200.000"))

        # Issue 15 -> 10@100 + 5@200 = 2000; unit cost 2000/15 = 133.333.
        ledger, unit_cost, total_cost = self.movement.apply_out(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.MATERIAL_ISSUE_OUT, date=TODAY,
            quantity=Decimal("15.000"))

        self.assertEqual(total_cost, Decimal("2000.000"))
        self.assertEqual(unit_cost, Decimal("133.333"))

        layers = {l.unit_cost: l for l in StockCostLayer.objects.filter(item=item)}
        self.assertEqual(layers[Decimal("100.000")].remaining_quantity, Decimal("0.000"))
        self.assertEqual(layers[Decimal("200.000")].remaining_quantity, Decimal("5.000"))

        bal = self._bal(item)
        self.assertEqual(bal.quantity, Decimal("5.000"))
        self.assertEqual(bal.average_unit_cost, Decimal("200.000"))  # remaining layer

    def test_weighted_average_item_ignores_layers(self):
        item = self._item("WAVG-SKU", ValuationMethods.WEIGHTED_AVG)
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=YESTERDAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("100.000"))
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("200.000"))

        # No layers created for a weighted-average item.
        self.assertEqual(StockCostLayer.objects.filter(item=item).count(), 0)

        # Issue 15 at the running average (150), not FIFO.
        _ledger, unit_cost, total_cost = self.movement.apply_out(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.MATERIAL_ISSUE_OUT, date=TODAY,
            quantity=Decimal("15.000"))
        self.assertEqual(unit_cost, Decimal("150.000"))
        self.assertEqual(total_cost, Decimal("2250.000"))
