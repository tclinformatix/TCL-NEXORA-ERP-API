"""
Batch / lot tracking on movements — FEFO + registration + keying
================================================================
Verifies the batch dimension end to end:
  - opening stock registers a batch and keys the balance by (item, …, batch)
  - a material issue on a batch-tracked item with no explicit batch is FEFO-filled
    (earliest expiry consumed first) and the chosen batch is snapshotted on the line
  - balances of different batches move independently
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item, Batch,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus,
)
from inventory_management.stock_management.utils.batch_service import (
    register_batch, resolve_out_batch,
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


class BatchBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="BAT1", company_name="Batch Co", company_short_name="BAT",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="BATUSR1", company_reference_id="BAT1",
            employee_full_name="Batcher", employee_status="active",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(company=cls.company, code="BAT-CAT", name="Bat Cat")
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Bat Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="BAT-SKU", sub_category=cls.sub, name="Bat Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom, is_batch_tracked=True,
        )
        cls.wh = Warehouse.objects.create(code="BAT-WH", name="Bat WH")

    def _seed_batch(self, batch_number, expiry_offset_days, qty="50.000", avg="500.000"):
        batch = Batch.objects.create(
            company=self.company, item=self.item, batch_number=batch_number,
            expiry_date=TODAY + timedelta(days=expiry_offset_days),
        )
        qty, avg = Decimal(qty), Decimal(avg)
        WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.wh, batch=batch,
            stock_status=StockStatus.AVAILABLE, quantity=qty,
            total_value=qty * avg, average_unit_cost=avg,
        )
        return batch

    def _bal(self, batch):
        return WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.wh, batch=batch, stock_status=StockStatus.AVAILABLE)


class TestBatchRegistration(BatchBase):

    def test_register_batch_is_idempotent(self):
        b1 = register_batch(self.item, batch_number="LOT-1", expiry_date=TODAY)
        b2 = register_batch(self.item, batch_number="LOT-1", expiry_date=TODAY)
        self.assertEqual(b1.pk, b2.pk)

    def test_batch_required_for_tracked_item_receipt(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            register_batch(self.item, batch_number=None)


class TestFEFOPicking(BatchBase):

    def test_issue_consumes_earliest_expiry_first(self):
        later = self._seed_batch("LOT-LATER", expiry_offset_days=90)
        sooner = self._seed_batch("LOT-SOON", expiry_offset_days=10)

        # FEFO resolver alone picks the earliest-expiry batch with enough stock.
        picked = resolve_out_batch(self.item, self.wh, Decimal("30.000"))
        self.assertEqual(picked.pk, sooner.pk)

        # Full issue cascade: no explicit batch -> FEFO consumes LOT-SOON.
        issue = MaterialIssue(
            company=self.company, warehouse=self.wh, issue_date=TODAY,
            issued_by=self.employee, created_by=self.employee, last_updated_by=self.employee,
        )
        issue.save()
        line = MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal("30.000"),
            created_by=self.employee, last_updated_by=self.employee,
        )
        line.save()

        MaterialIssueStockService().post_issue(issue, self.employee)

        line.refresh_from_db()
        self.assertEqual(line.batch_id, sooner.pk)
        self.assertEqual(self._bal(sooner).quantity, Decimal("20.000"))   # 50 - 30
        self.assertEqual(self._bal(later).quantity, Decimal("50.000"))    # untouched
