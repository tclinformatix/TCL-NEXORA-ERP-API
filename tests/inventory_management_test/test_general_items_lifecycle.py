"""
General (non-budget) items lifecycle — receipt from requisition + direct-cost consumption
==========================================================================================
Service-level tests (mirroring the GRN / material-issue cascade test strategy, so they run
below the HRM permission layer):

  R1  Requisition-general receipt cascade — approving a REQUISITION_GENERAL GRN books stock
      straight into AVAILABLE (no QC), posts Dr Inventory / Cr Inventory-adjustment (suspense),
      increments the requisition line's received_quantity, and creates NO payable.
  R2  Reversal unwinds R1 — stock back out, requisition received back to zero.
  D1  Direct-cost consumption — a project-tagged issue of a GENERAL_ITEMS requisition line
      posts Dr Direct Cost / Cr Inventory (project tagged as sub-ledger party) and does NOT
      capitalize WIP.
  D2  Budgeted consumption still capitalizes WIP (guards the 3-way split didn't regress).
  S1  create_from_requisition seeds a general line capped at AVAILABLE stock.
"""

from decimal import Decimal

from accounting.models import Account, JournalEntry, JournalLine
from cost_center.models import CostCenter, CostCenterType
from project_management.models import Project, ProjectType
from requisition_management.models import Requisition, RequisitionLineItem
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus, GoodsReceiptNoteSource,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import (
    GRNApprovalService,
)
from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus,
)
from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockStatus, StockMovementType,
)
from project_management.planning_and_forecasting.models.wip import WIPEntry

from .test_material_issue_workflow import MaterialIssueBase, TODAY


class GeneralItemsBase(MaterialIssueBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Project chain so the receipt cascade can resolve the company snapshot.
        cls.project_type = ProjectType.objects.create(company=cls.company, type_name="GI Type")
        cls.project = Project.objects.create(
            project_code="PRJ-GI-01", project_name="General Items Project",
            project_type=cls.project_type,
        )
        cc_type = CostCenterType.objects.create(company=cls.company, type_name="GI CC Type")
        cls.cost_center = CostCenter.objects.create(
            cost_center_type=cc_type, cost_center_name="GI CC", cost_center_project=cls.project,
        )
        # Accounts for the new legs.
        cls.adjustment_account = Account.objects.create(
            company=cls.company, code="1310", name="Inventory Adjustment", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.direct_cost_account = Account.objects.create(
            company=cls.company, code="5100", name="Direct Costs", account_type="EXPENSE",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.wip_account = Account.objects.create(
            company=cls.company, code="1180", name="WIP - Projects", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.category.adjustment_account = cls.adjustment_account
        cls.category.direct_cost_account = cls.direct_cost_account
        cls.category.wip_account = cls.wip_account
        cls.category.save(update_fields=['adjustment_account', 'direct_cost_account', 'wip_account'])

    def _make_requisition(self, qty="40.000", item_type='GENERAL_ITEMS', no="REQ-GI-0001"):
        requisition = Requisition.objects.create(
            requisition_no=no, project=self.project,
            from_store=self.warehouse, to_store=self.warehouse, cost_center=self.cost_center,
            requested_by=self.employee, created_by=self.employee, requisition_status='APPROVED',
        )
        req_line = RequisitionLineItem(
            requisition=requisition, line_no=1, requisition_item=self.item,
            requisition_item_type=item_type,
            requisition_quantity=Decimal(qty), unit=self.uom, unit_price=Decimal("500.000"),
        )
        req_line.save()
        return requisition, req_line

    def _make_general_grn(self, req_line, qty="25.000", unit_cost="480.000"):
        grn = GoodsReceiptNote(
            source_type=GoodsReceiptNoteSource.REQUISITION_GENERAL,
            requisition=req_line.requisition, warehouse=self.warehouse,
            receive_date=TODAY, received_by=self.employee,
            created_by=self.employee, last_updated_by=self.employee,
            status=GoodsReceiptNoteStatus.DRAFT,
        )
        grn.save()
        GoodsReceiptNoteLineItem(
            grn=grn, line_no=1, requisition_line=req_line, item=self.item,
            received_quantity=Decimal(qty), received_unit_cost=Decimal(unit_cost),
            created_by=self.employee, last_updated_by=self.employee,
        ).save()
        return grn


class TestRequisitionGeneralReceipt(GeneralItemsBase):

    def test_receipt_cascade_books_available_and_suspense(self):
        _requisition, req_line = self._make_requisition(qty="40.000")
        grn = self._make_general_grn(req_line, qty="25.000", unit_cost="480.000")

        GRNApprovalService()._execute_approval_cascade(grn, self.employee)
        grn.refresh_from_db()

        # Status APPROVED, no payable.
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.APPROVED)
        self.assertIsNone(grn.purchase_payable_id)

        # Stock landed straight in AVAILABLE (no quarantine).
        bal = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.AVAILABLE,
        )
        self.assertEqual(bal.quantity, Decimal("25.000"))
        self.assertTrue(InventoryStockLedger.objects.filter(
            grn=grn, movement_type=StockMovementType.REQUISITION_RECEIPT,
        ).exists())
        self.assertFalse(InventoryStockLedger.objects.filter(
            grn=grn, stock_status=StockStatus.QUARANTINE,
        ).exists())

        # Voucher: Dr Inventory / Cr Inventory-adjustment (suspense) for 25 * 480 = 12000.
        entry = JournalEntry.objects.filter(external_id=str(grn.pk)).order_by('-id').first()
        self.assertIsNotNone(entry)
        inv_dr = JournalLine.objects.filter(entry=entry, account=self.inventory_account, debit__gt=0).first()
        adj_cr = JournalLine.objects.filter(entry=entry, account=self.adjustment_account, credit__gt=0).first()
        self.assertIsNotNone(inv_dr)
        self.assertIsNotNone(adj_cr)
        self.assertEqual(inv_dr.debit, Decimal("12000.000"))
        self.assertEqual(adj_cr.credit, Decimal("12000.000"))

        # Requisition received axis reflects the receipt.
        req_line.refresh_from_db()
        self.assertEqual(req_line.received_quantity, Decimal("25.000"))
        self.assertEqual(req_line.receive_status, 'PARTIALLY_RECEIVED')

    def test_reversal_unwinds_stock_and_requisition(self):
        _requisition, req_line = self._make_requisition(qty="40.000")
        grn = self._make_general_grn(req_line, qty="25.000", unit_cost="480.000")
        svc = GRNApprovalService()
        svc._execute_approval_cascade(grn, self.employee)
        grn.refresh_from_db()

        svc.reverse(grn, reversed_by=self.employee, reason="undo")
        grn.refresh_from_db()

        self.assertTrue(grn.is_reversed)
        bal = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.AVAILABLE,
        )
        self.assertEqual(bal.quantity, Decimal("0.000"))
        req_line.refresh_from_db()
        self.assertEqual(req_line.received_quantity, Decimal("0.000"))
        self.assertEqual(req_line.receive_status, 'NOT_RECEIVED')


class TestDirectCostConsumption(GeneralItemsBase):

    def _make_project_issue(self, req_line, qty="20.000"):
        issue = MaterialIssue(
            company=self.company, warehouse=self.warehouse, status=MaterialIssueStatus.PENDING_APPROVAL,
            issue_date=TODAY, issued_by=self.employee, created_by=self.employee,
            last_updated_by=self.employee, project=self.project, cost_center=self.cost_center,
            requisition=req_line.requisition,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal(qty),
            requisition_line=req_line, created_by=self.employee, last_updated_by=self.employee,
        ).save()
        return issue

    def test_general_project_consumption_posts_direct_cost(self):
        self._seed_available("100.000", "500.000")
        _requisition, req_line = self._make_requisition(qty="40.000", item_type='GENERAL_ITEMS')
        issue = self._make_project_issue(req_line, qty="20.000")

        MaterialIssueService()._execute_issue_cascade(issue, self.employee)

        entry = JournalEntry.objects.filter(external_id=str(issue.pk)).order_by('-id').first()
        self.assertIsNotNone(entry)
        # Dr Direct Cost (20 * 500 = 10000), project tagged; NOT WIP, NOT COGS.
        dc = JournalLine.objects.filter(entry=entry, account=self.direct_cost_account, debit__gt=0).first()
        self.assertIsNotNone(dc)
        self.assertEqual(dc.debit, Decimal("10000.000"))
        self.assertEqual(dc.subsidiary_entity_type, 'PROJECT')
        self.assertFalse(JournalLine.objects.filter(
            entry=entry, account=self.wip_account, debit__gt=0).exists())
        # No WIP subledger entry for non-budget consumption.
        self.assertFalse(WIPEntry.objects.filter(source_object_id=str(issue.pk)).exists())

    def test_budgeted_consumption_still_capitalizes_wip(self):
        # A free-form project issue (no requisition line) preserves the prior WIP behavior.
        self._seed_available("100.000", "500.000")
        issue = MaterialIssue(
            company=self.company, warehouse=self.warehouse, status=MaterialIssueStatus.PENDING_APPROVAL,
            issue_date=TODAY, issued_by=self.employee, created_by=self.employee,
            last_updated_by=self.employee, project=self.project, cost_center=self.cost_center,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item, quantity=Decimal("10.000"),
            created_by=self.employee, last_updated_by=self.employee,
        ).save()

        MaterialIssueService()._execute_issue_cascade(issue, self.employee)

        entry = JournalEntry.objects.filter(external_id=str(issue.pk)).order_by('-id').first()
        self.assertTrue(JournalLine.objects.filter(
            entry=entry, account=self.wip_account, debit__gt=0).exists())
        self.assertTrue(WIPEntry.objects.filter(source_object_id=str(issue.pk)).exists())


class TestGeneralIssueSeedingCappedByStock(GeneralItemsBase):

    def test_create_from_requisition_caps_general_line_at_stock(self):
        # Requisition wants 40; only 15 in stock → the general issue line seeds at 15.
        self._seed_available("15.000", "500.000")
        requisition, _req_line = self._make_requisition(qty="40.000", item_type='GENERAL_ITEMS')

        issue = MaterialIssueService().create_from_requisition(
            requisition, self.company, self.employee,
            warehouse=self.warehouse, project=self.project, cost_center=self.cost_center,
        )
        line = issue.line_items.get()
        self.assertEqual(line.quantity, Decimal("15.000"))
