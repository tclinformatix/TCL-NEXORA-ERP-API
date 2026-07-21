"""
Serial-number tracking on movements
===================================
Verifies the serial lifecycle:
  - opening stock registers serials (status IN_STOCK) and links them to the ledger row
  - a material issue consumes a specific serial (status -> ISSUED), leaving others in stock
  - serial count must equal the line quantity for serial-tracked items
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from django.core.exceptions import ValidationError

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item, SerialNumber,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus, StockLedgerSerial,
)
from inventory_management.stock_management.utils.serial_service import validate_line_serials
from inventory_management.opening_stock.models import OpeningStock, OpeningStockLineItem
from inventory_management.opening_stock.utils.opening_stock_stock_service import (
    OpeningStockStockService,
)
from inventory_management.material_issue.models import MaterialIssue, MaterialIssueLineItem
from inventory_management.material_issue.utils.material_issue_stock_service import (
    MaterialIssueStockService,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# Models validate dates against timezone.now().date() (UTC). date.today() is the
# LOCAL date, and TIME_ZONE is Asia/Dhaka (UTC+6) — so every evening local time it
# runs a day ahead of UTC and 'cannot be in the future' validation fails.
TODAY = timezone.now().date()


class SerialBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="SER1", company_name="Serial Co", company_short_name="SER",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="SERUSR1", company_reference_id="SER1",
            employee_full_name="Serializer", employee_status="active",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Units", symbol="ea")
        cls.category = ItemCategory.objects.create(company=cls.company, code="SER-CAT", name="Ser Cat")
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Ser Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="SER-SKU", sub_category=cls.sub, name="Ser Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom, is_serial_tracked=True,
        )
        cls.wh = Warehouse.objects.create(code="SER-WH", name="Ser WH")

    def _open_two_serials(self):
        opening = OpeningStock(
            company=self.company, warehouse=self.wh, opening_date=TODAY, created_by=self.employee,
        )
        opening.save()
        OpeningStockLineItem(
            opening_stock=opening, line_no=1, item=self.item, quantity=Decimal("2.000"),
            unit_cost=Decimal("100.000"), serial_numbers=["SN1", "SN2"], created_by=self.employee,
        ).save()
        OpeningStockStockService().post_opening(opening, self.employee)
        return opening


class TestSerialLifecycle(SerialBase):

    def test_opening_registers_serials_in_stock(self):
        self._open_two_serials()
        self.assertEqual(
            SerialNumber.objects.filter(item=self.item,
                                        status=SerialNumber.SerialStatus.IN_STOCK).count(), 2)
        self.assertEqual(StockLedgerSerial.objects.count(), 2)
        bal = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.wh, stock_status=StockStatus.AVAILABLE)
        self.assertEqual(bal.quantity, Decimal("2.000"))

    def test_issue_consumes_specific_serial(self):
        self._open_two_serials()
        issue = MaterialIssue(
            company=self.company, warehouse=self.wh, issue_date=TODAY,
            issued_by=self.employee, created_by=self.employee, last_updated_by=self.employee,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal("1.000"),
            serial_numbers=["SN1"], created_by=self.employee, last_updated_by=self.employee,
        ).save()

        MaterialIssueStockService().post_issue(issue, self.employee)

        sn1 = SerialNumber.objects.get(item=self.item, serial_no="SN1")
        sn2 = SerialNumber.objects.get(item=self.item, serial_no="SN2")
        self.assertEqual(sn1.status, SerialNumber.SerialStatus.ISSUED)
        self.assertEqual(sn2.status, SerialNumber.SerialStatus.IN_STOCK)
        bal = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.wh, stock_status=StockStatus.AVAILABLE)
        self.assertEqual(bal.quantity, Decimal("1.000"))


class TestSerialValidation(SerialBase):

    def test_count_must_match_quantity(self):
        with self.assertRaises(ValidationError):
            validate_line_serials(self.item, Decimal("2"), ["only-one"])

    def test_non_tracked_item_rejects_serials(self):
        plain = Item.objects.create(
            company=self.company, sku="PLAIN", sub_category=self.sub, name="Plain",
            base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
        )
        with self.assertRaises(ValidationError):
            validate_line_serials(plain, Decimal("1"), ["SN9"])
