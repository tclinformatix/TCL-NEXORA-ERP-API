"""
Stock reservation / available-to-promise tests
==============================================
  - reserve() lowers ATP and opens an ACTIVE reservation
  - a second reservation beyond ATP is blocked
  - consume() settles a fulfilled reservation (reserved drops, status CONSUMED)
  - release() returns soft-committed stock to ATP
"""

from decimal import Decimal

from django.test import TestCase
from django.core.exceptions import ValidationError

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus, StockReservation,
)
from inventory_management.stock_management.utils import reservation_service
from snapshot.models import CompanyModelSnapShot


class ReservationBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="RES1", company_name="Res Co", company_short_name="RES",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(company=cls.company, code="RES-CAT", name="Res Cat")
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Res Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="RES-SKU", sub_category=cls.sub, name="Res Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.wh = Warehouse.objects.create(code="RES-WH", name="Res WH")
        # A stand-in demand document (any saved model works as a generic source).
        cls.source = Warehouse.objects.create(code="RES-SRC", name="Res Source")

    def _seed(self, qty="100.000", avg="500.000"):
        qty, avg = Decimal(qty), Decimal(avg)
        return WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.wh,
            stock_status=StockStatus.AVAILABLE, quantity=qty,
            total_value=qty * avg, average_unit_cost=avg,
        )

    def _bal(self):
        return WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.wh, bin=None, batch=None,
            stock_status=StockStatus.AVAILABLE)


class TestReservation(ReservationBase):

    def test_reserve_lowers_atp(self):
        self._seed("100.000")
        r = reservation_service.reserve(self.company, self.source, self.item, self.wh, Decimal("30.000"))
        bal = self._bal()
        self.assertEqual(bal.reserved_quantity, Decimal("30.000"))
        self.assertEqual(bal.available_to_promise, Decimal("70.000"))
        self.assertEqual(r.status, StockReservation.ReservationStatus.ACTIVE)
        self.assertEqual(
            reservation_service.available_to_promise(self.item, self.wh), Decimal("70.000"))

    def test_reserve_beyond_atp_blocked(self):
        self._seed("100.000")
        reservation_service.reserve(self.company, self.source, self.item, self.wh, Decimal("70.000"))
        with self.assertRaises(ValidationError):
            reservation_service.reserve(self.company, self.source, self.item, self.wh, Decimal("40.000"))

    def test_consume_settles_reservation(self):
        self._seed("100.000")
        r = reservation_service.reserve(self.company, self.source, self.item, self.wh, Decimal("30.000"))
        reservation_service.consume(r)
        r.refresh_from_db()
        self.assertEqual(r.status, StockReservation.ReservationStatus.CONSUMED)
        self.assertEqual(self._bal().reserved_quantity, Decimal("0.000"))

    def test_release_returns_to_atp(self):
        self._seed("100.000")
        r = reservation_service.reserve(self.company, self.source, self.item, self.wh, Decimal("30.000"))
        reservation_service.release_for_source(self.source)
        r.refresh_from_db()
        self.assertEqual(r.status, StockReservation.ReservationStatus.RELEASED)
        self.assertEqual(self._bal().reserved_quantity, Decimal("0.000"))
        self.assertEqual(self._bal().available_to_promise, Decimal("100.000"))
