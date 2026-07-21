"""
Material Issue → receipt provenance
===================================
A material issue withdraws from a warehouse bucket, not from a document, so the link
back to the GRN that supplied the stock has to be established rather than read off.
These tests pin the four ways that can go:

  - FIFO_LAYER  — the withdrawal consumed specific cost layers; each names its receipt,
                  including the case where one line spans two GRNs
  - BATCH       — non-FIFO but batch-tracked; the batch names its receipt
  - UNTRACEABLE — commingled weighted-average stock: no link is invented
  - EXPLICIT    — issued from a GRN; the user's assertion is not overwritten

Also pins that `apply_out` still reports the consumed layers without changing valuation.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item, ValuationMethods, Batch,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    StockStatus, StockMovementType,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueLineSource,
    MaterialIssueStatus, SourceLinkBasis,
)
from inventory_management.material_issue.utils import material_issue_source_service
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# MaterialIssue.clean() rejects a future issue_date, comparing against
# timezone.now().date() (UTC). Using date.today() (local) here makes these tests fail for
# the hours when the local date is ahead of UTC.
TODAY = timezone.now().date()
YESTERDAY = TODAY - timedelta(days=1)


class SourceLinkageBase(TestCase):
    """
    Builds a real PO → GRN → stock chain so the provenance walk has something truthful
    to find. The GRN lines are created directly (rather than through the GRN approval
    service) to keep these tests about the linkage, not the receipt workflow.
    """

    @classmethod
    def setUpTestData(cls):
        from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNote, GoodsReceiptNoteLineItem,
        )

        from accounting.models import Currency

        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="SRC1", company_name="Source Co", company_short_name="SRC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="SRC-EMP-1", employee_full_name="Source Tester",
            company_reference_id=cls.company.reference_id,
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="SRC-CAT", name="Source Cat")
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Source Sub")
        cls.wh = Warehouse.objects.create(
            code="SRC-WH", name="Source WH", warehouse_type="CENTRAL",
            address="Test", is_active=True,
        )
        cls.movement = StockMovementService()

        from supplier_management.models import Vendor

        cls.currency = Currency.objects.create(
            code="SRCC", name="Source Currency", symbol="S", precision=2)
        cls.vendor = Vendor.objects.create(
            company=cls.company, supplier_name="Source Vendor", office_address="Test",
            bank_name="B", branch_name="Br", account_name="A", account_no="1",
            bank_routing_no="1",
        )
        cls.po = PurchaseOrder.objects.create(
            company=cls.company,
            po_no="SRC-PO-1", purchaser=cls.employee, supplier=cls.vendor,
            purchase_currency=cls.currency, exchange_currency=cls.currency,
            expected_delivery_date=TODAY, delivery_address="Test",
            created_by=cls.employee, last_updated_by=cls.employee,
        )
        def make_grn(grn_no, challan, when):
            return GoodsReceiptNote.objects.create(
                grn_no=grn_no, purchase_order=cls.po, challan_no=challan,
                receive_date=when, received_by=cls.employee, warehouse=cls.wh,
                created_by=cls.employee, last_updated_by=cls.employee,
            )

        cls.grn_a = make_grn("SRC-GRN-A", "SRC-CH-A", YESTERDAY)
        cls.grn_b = make_grn("SRC-GRN-B", "SRC-CH-B", TODAY)
        cls._po_line_model = PurchaseOrderLineItems
        cls._grn_line_model = GoodsReceiptNoteLineItem

    def _item(self, sku, method, batch_tracked=False):
        return Item.objects.create(
            company=self.company, sku=sku, sub_category=self.sub, name=sku,
            base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
            valuation_method_override=method,
            is_batch_tracked=batch_tracked,
        )

    def _po_line(self, item, line_no, qty, price):
        return self._po_line_model.objects.create(
            purchase_order=self.po, line_no=line_no, item=item,
            ordered_quantity=qty, order_unit=self.uom, unit_price=price,
            created_by=self.employee, last_updated_by=self.employee,
        )

    def _grn_line(self, grn, po_line, line_no, qty, batch=None):
        return self._grn_line_model.objects.create(
            grn=grn, line_no=line_no, po_line_item=po_line,
            received_quantity=qty, accepted_quantity=qty, batch=batch,
            created_by=self.employee, last_updated_by=self.employee,
        )

    def _receive(self, item, qty, unit_cost, when, grn, grn_line, batch=None):
        """Book stock into AVAILABLE, tagged with the GRN line that brought it in."""
        return self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            # QC_RELEASE_IN is how received goods actually land in AVAILABLE
            # (GRN receipt posts to QUARANTINE first).
            movement_type=StockMovementType.QC_RELEASE_IN, date=when,
            quantity=qty, unit_cost=unit_cost, batch=batch,
            stock_status=StockStatus.AVAILABLE,
            source_links={'grn': grn, 'grn_line': grn_line},
            employee=self.employee,
        )

    def _issue(self, item, qty, batch=None, grn_line=None, basis=None):
        """A saved DRAFT issue with a single line, ready for the stock service."""
        issue = MaterialIssue.objects.create(
            company=self.company, warehouse=self.wh,
            status=MaterialIssueStatus.DRAFT, issue_date=TODAY,
            issued_by=self.employee, created_by=self.employee, last_updated_by=self.employee,
        )
        line = MaterialIssueLineItem.objects.create(
            material_issue=issue, line_no=1, item=item, quantity=qty, batch=batch,
            grn_line=grn_line,
            source_link_basis=basis or SourceLinkBasis.UNTRACEABLE,
            created_by=self.employee, last_updated_by=self.employee,
        )
        return issue, line


class TestFifoProvenance(SourceLinkageBase):

    def test_single_receipt_stamps_that_grn(self):
        item = self._item("SRC-FIFO-1", ValuationMethods.FIFO)
        po_line = self._po_line(item, 1, Decimal("10"), Decimal("100"))
        grn_line = self._grn_line(self.grn_a, po_line, 1, Decimal("10"))
        self._receive(item, Decimal("10.000"), Decimal("100.000"), YESTERDAY,
                      self.grn_a, grn_line)

        issue, line = self._issue(item, Decimal("4.000"))
        from inventory_management.material_issue.utils.material_issue_stock_service import (
            MaterialIssueStockService,
        )
        MaterialIssueStockService().post_issue(issue, self.employee)

        line.refresh_from_db()
        self.assertEqual(line.source_link_basis, SourceLinkBasis.FIFO_LAYER)
        self.assertEqual(line.grn_line_id, grn_line.pk)
        self.assertEqual(line.purchase_order_line_id, po_line.pk)

        sources = list(line.sources.all())
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].quantity, Decimal("4.000"))

        issue.refresh_from_db()
        self.assertEqual(issue.purchase_order_id, self.po.pk)

    def test_line_spanning_two_receipts_splits_and_takes_dominant(self):
        """A FIFO withdrawal across two GRNs records both, and reports the larger."""
        item = self._item("SRC-FIFO-2", ValuationMethods.FIFO)
        po_line = self._po_line(item, 2, Decimal("20"), Decimal("100"))
        grn_line_a = self._grn_line(self.grn_a, po_line, 1, Decimal("10"))
        grn_line_b = self._grn_line(self.grn_b, po_line, 1, Decimal("10"))
        self._receive(item, Decimal("10.000"), Decimal("100.000"), YESTERDAY,
                      self.grn_a, grn_line_a)
        self._receive(item, Decimal("10.000"), Decimal("200.000"), TODAY,
                      self.grn_b, grn_line_b)

        # 15 units → 10 from the older receipt, 5 from the newer.
        issue, line = self._issue(item, Decimal("15.000"))
        from inventory_management.material_issue.utils.material_issue_stock_service import (
            MaterialIssueStockService,
        )
        total = MaterialIssueStockService().post_issue(issue, self.employee)

        # Valuation is unchanged by the provenance work: 10*100 + 5*200 = 2000.
        self.assertEqual(total, Decimal("2000.000"))

        line.refresh_from_db()
        sources = {s.grn_line_id: s for s in line.sources.all()}
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[grn_line_a.pk].quantity, Decimal("10.000"))
        self.assertEqual(sources[grn_line_b.pk].quantity, Decimal("5.000"))
        self.assertEqual(sources[grn_line_a.pk].unit_cost, Decimal("100.000"))
        self.assertEqual(sources[grn_line_b.pk].unit_cost, Decimal("200.000"))

        # The dominant receipt (10 units) represents the line.
        self.assertEqual(line.grn_line_id, grn_line_a.pk)
        self.assertEqual(line.source_link_basis, SourceLinkBasis.FIFO_LAYER)

        # The split sums back to the line quantity — no units invented or lost.
        self.assertEqual(
            sum(s.quantity for s in line.sources.all()), line.quantity)


class TestBatchProvenance(SourceLinkageBase):

    def test_batch_tracked_weighted_average_resolves_via_batch(self):
        item = self._item("SRC-BATCH-1", ValuationMethods.WEIGHTED_AVG, batch_tracked=True)
        batch = Batch.objects.create(
            company=self.company, item=item, batch_number="SRC-B-1")
        po_line = self._po_line(item, 3, Decimal("10"), Decimal("50"))
        grn_line = self._grn_line(self.grn_a, po_line, 2, Decimal("10"), batch=batch)
        self._receive(item, Decimal("10.000"), Decimal("50.000"), YESTERDAY,
                      self.grn_a, grn_line, batch=batch)

        issue, line = self._issue(item, Decimal("3.000"), batch=batch)
        from inventory_management.material_issue.utils.material_issue_stock_service import (
            MaterialIssueStockService,
        )
        MaterialIssueStockService().post_issue(issue, self.employee)

        line.refresh_from_db()
        # No cost layers exist for a weighted-average item, so this can only have come
        # from the batch walk.
        self.assertEqual(line.source_link_basis, SourceLinkBasis.BATCH)
        self.assertEqual(line.grn_line_id, grn_line.pk)


class TestUntraceable(SourceLinkageBase):

    def test_commingled_weighted_average_stock_records_no_source(self):
        """
        The important negative case: two receipts averaged into one bucket cannot be told
        apart, so no GRN is guessed.
        """
        item = self._item("SRC-WAVG-1", ValuationMethods.WEIGHTED_AVG)
        po_line = self._po_line(item, 4, Decimal("20"), Decimal("100"))
        grn_line_a = self._grn_line(self.grn_a, po_line, 3, Decimal("10"))
        grn_line_b = self._grn_line(self.grn_b, po_line, 2, Decimal("10"))
        self._receive(item, Decimal("10.000"), Decimal("100.000"), YESTERDAY,
                      self.grn_a, grn_line_a)
        self._receive(item, Decimal("10.000"), Decimal("200.000"), TODAY,
                      self.grn_b, grn_line_b)

        issue, line = self._issue(item, Decimal("5.000"))
        from inventory_management.material_issue.utils.material_issue_stock_service import (
            MaterialIssueStockService,
        )
        MaterialIssueStockService().post_issue(issue, self.employee)

        line.refresh_from_db()
        self.assertEqual(line.source_link_basis, SourceLinkBasis.UNTRACEABLE)
        self.assertIsNone(line.grn_line_id)
        self.assertEqual(line.sources.count(), 0)

        issue.refresh_from_db()
        self.assertIsNone(issue.purchase_order_id)


class TestExplicitWins(SourceLinkageBase):

    def test_explicit_grn_link_is_not_overwritten_by_derivation(self):
        """An issue raised from a GRN keeps the user's assertion, not a FIFO guess."""
        item = self._item("SRC-EXP-1", ValuationMethods.FIFO)
        po_line = self._po_line(item, 5, Decimal("20"), Decimal("100"))
        grn_line_a = self._grn_line(self.grn_a, po_line, 4, Decimal("10"))
        grn_line_b = self._grn_line(self.grn_b, po_line, 3, Decimal("10"))
        self._receive(item, Decimal("10.000"), Decimal("100.000"), YESTERDAY,
                      self.grn_a, grn_line_a)
        self._receive(item, Decimal("10.000"), Decimal("200.000"), TODAY,
                      self.grn_b, grn_line_b)

        # FIFO would consume grn_line_a first; the user asserted grn_line_b.
        issue, line = self._issue(
            item, Decimal("5.000"), grn_line=grn_line_b, basis=SourceLinkBasis.EXPLICIT)
        from inventory_management.material_issue.utils.material_issue_stock_service import (
            MaterialIssueStockService,
        )
        MaterialIssueStockService().post_issue(issue, self.employee)

        line.refresh_from_db()
        self.assertEqual(line.source_link_basis, SourceLinkBasis.EXPLICIT)
        self.assertEqual(line.grn_line_id, grn_line_b.pk)


class TestApplyOutContract(SourceLinkageBase):

    def test_apply_out_reports_layers_without_changing_valuation(self):
        item = self._item("SRC-CONTRACT-1", ValuationMethods.FIFO)
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=YESTERDAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("100.000"))
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("200.000"))

        # Still a 3-tuple — the five other movement services depend on this.
        ledger, unit_cost, total_cost = self.movement.apply_out(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.MATERIAL_ISSUE_OUT, date=TODAY,
            quantity=Decimal("15.000"))

        self.assertEqual(total_cost, Decimal("2000.000"))
        self.assertEqual(unit_cost, Decimal("133.333"))

        consumed = getattr(ledger, 'consumed_cost_layers', None)
        self.assertIsNotNone(consumed)
        self.assertEqual([q for _layer, q in consumed],
                         [Decimal("10.000"), Decimal("5.000")])

    def test_weighted_average_withdrawal_reports_no_layers(self):
        item = self._item("SRC-CONTRACT-2", ValuationMethods.WEIGHTED_AVG)
        self.movement.apply_in(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
            quantity=Decimal("10.000"), unit_cost=Decimal("100.000"))
        ledger, _uc, _tc = self.movement.apply_out(
            company=self.company, item=item, warehouse=self.wh,
            movement_type=StockMovementType.MATERIAL_ISSUE_OUT, date=TODAY,
            quantity=Decimal("5.000"))
        self.assertEqual(getattr(ledger, 'consumed_cost_layers'), [])
