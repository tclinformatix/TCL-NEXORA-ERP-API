"""
GRN Workflow Tests — Full lifecycle from DRAFT to APPROVED + REVERSED
======================================================================
Tests the full GRN lifecycle:
  create → add_lines → submit_inspection → mark_inspected → submit_approval
  → (signatory approve) → APPROVED (stock, journal, PO update, payable)
  → reverse (full undo)

Strategy
--------
- API tests (HTTP via DRF test client) for all lifecycle endpoints
- Direct service call for the approval cascade to avoid signatory engine setup
- GRNJournalPostingService.post_grn_journal is mocked to skip full accounting
  setup while still testing that the cascade wires it correctly
- Stock posting and payable creation run against the real DB
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch, MagicMock, PropertyMock

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework import status

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalEntry,
    CompanyAccountingConfig,
)
from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance,
)
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
)
from procurement.purchase_payable.models import (
    ProcurementAccountingConfig, PurchasePayableRecord, PayableStatus,
)
from project_management.models import ProjectType, Project
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier


# Models validate dates against timezone.now().date() (UTC). date.today() is the
# LOCAL date, and TIME_ZONE is Asia/Dhaka (UTC+6) — so every evening local time it
# runs a day ahead of UTC and 'cannot be in the future' validation fails.
TODAY = timezone.now().date()
TOMORROW = TODAY + timedelta(days=7)


class GRNWorkflowBase(TestCase):
    """
    Full object graph required for GRN lifecycle tests.
    Accounting (Journal, Account, FiscalPeriod) created here so tests
    that mock the journal service still have valid FK targets.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="GRN99",
            company_name="GRN Test Co",
            company_short_name="GTC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="GRNUSR01",
            company_reference_id="GRN99",
            employee_full_name="GRN Test User",
            employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company,
            code="BDT",
            name="Bangladeshi Taka",
            symbol="BDT",
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company,
            supplier_name="GRN Test Supplier",
            office_address="Dhaka",
            bank_name="Test Bank",
            branch_name="Main",
            account_name="Supplier Account",
            account_no="11223344",
            bank_routing_no="99887766",
        )
        cls.uom = UnitOfMeasure.objects.create(
            company=cls.company, name="Pieces", symbol="pcs",
        )

        # Create CompanyAccountingConfig FIRST — Account.clean() calls get_or_create(company)
        # which would auto-create a config without currency if this isn't done first.
        cls.accounting_config, _ = CompanyAccountingConfig.objects.get_or_create(
            company=cls.company,
            defaults={'currency': cls.currency},
        )
        if cls.accounting_config.currency_id != cls.currency.pk:
            cls.accounting_config.currency = cls.currency
            cls.accounting_config.save(update_fields=['currency'])

        # Accounting objects (Account.clean() calls get_config() — config must already exist)
        cls.inventory_account = Account.objects.create(
            company=cls.company,
            code="1001",
            name="Inventory",
            account_type="ASSET",
            normal_balance="DEBIT",
            created_by_user_type="SYSTEM",
            updated_by_user_type="SYSTEM",
        )
        cls.ap_account = Account.objects.create(
            company=cls.company,
            code="2001",
            name="Accounts Payable",
            account_type="LIABILITY",
            normal_balance="CREDIT",
            created_by_user_type="SYSTEM",
            updated_by_user_type="SYSTEM",
        )
        cls.grn_journal = Journal.objects.create(
            company=cls.company,
            name="Purchase Journal",
            category="PURCHASE",
            default_currency=cls.currency,
        )
        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company,
            start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31),
            is_active=True,
            is_closed=False,
        )
        cls.fiscal_period = FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year,
            name="Current Period",
            start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31),
            status="OPEN",
        )
        cls.procurement_config = ProcurementAccountingConfig.objects.create(
            company=cls.company,
            default_ap_account=cls.ap_account,
            default_grn_journal=cls.grn_journal,
        )

        # Item hierarchy
        cls.category = ItemCategory.objects.create(
            company=cls.company,
            code="GRN-CAT-01",
            name="GRN Test Category",
            inventory_account=cls.inventory_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(
            category=cls.category, name="GRN Sub-Cat",
        )
        cls.item = Item.objects.create(
            company=cls.company,
            sku="GRN-SKU-01",
            sub_category=cls.sub_category,
            name="GRN Test Item",
            base_uom=cls.uom,
            purchase_uom=cls.uom,
            sale_uom=cls.uom,
        )

        # Warehouse
        cls.warehouse = Warehouse.objects.create(
            code="GRN-WH-01",
            name="GRN Test Warehouse",
        )

        # Approved PO with one line item
        cls.po = PurchaseOrder(
            company=cls.company,
            po_no="GRN-PO-TEST-001",
            supplier=cls.supplier,
            purchase_currency=cls.currency,
            exchange_currency=cls.currency,
            # ModelSettings.DECIMAL_PLACES is 3 — a 6dp literal fails full_clean().
            exchange_rate=Decimal("1.000"),
            purchaser=cls.employee,
            created_by=cls.employee,
            expected_delivery_date=TOMORROW,
            delivery_address="Test Address",
            status=PurchaseOrderStatusChoices.APPROVED,
        )
        cls.po.save()

        cls.po_line = PurchaseOrderLineItems.objects.create(
            purchase_order=cls.po,
            line_no=1,
            item=cls.item,
            order_unit=cls.uom,
            ordered_quantity=Decimal("100.000"),
            unit_price=Decimal("500.000"),
            created_by=cls.employee,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer test_grn_token")

        # Mock HRM token validation — ERPUser requires user_id + username
        self.patcher_token = patch(
            "authentication.client.HRMAuthClient.validate_token",
            return_value={
                "user_id": "GRNUSR01",
                "username": "GRNUSR01",
                "email": "grn_test@test.com",
            },
        )
        self.patcher_token.start()
        self.addCleanup(self.patcher_token.stop)

        # Mock user data resolution
        self.patcher_user = patch(
            "authentication.user_handler.UserHandler.prepare_user_data",
            return_value={"user_id": "GRNUSR01"},
        )
        self.patcher_user.start()
        self.addCleanup(self.patcher_user.stop)

        # Mock HRM company resolution (avoids a live call to the HRM service at :8000)
        self.patcher_company = patch(
            "system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company",
            return_value=(self.company, [self.company]),
        )
        self.patcher_company.start()
        self.addCleanup(self.patcher_company.stop)

        # Grant the HRM feature permissions the GRN views are gated on (@require_hrm_permission).
        # Denial is covered separately in TestGRNPermissionGate.
        self.patcher_hrm_perm = patch(
            "permission_manager.client.HRMPermissionClient.check_user_permission",
            return_value=True,
        )
        self.patcher_hrm_perm.start()
        self.addCleanup(self.patcher_hrm_perm.stop)

        # Mock the company-permission guard (HRM-backed) to a no-op
        self.patcher_perm = patch(
            "system_manager.utils.system_manager_utils.SystemManager._check_user_company_permission",
            return_value=None,
        )
        self.patcher_perm.start()
        self.addCleanup(self.patcher_perm.stop)

        # Mock signatory detail/history lookups used by GRNDetailSerializer (need a real
        # employee profile / HRM context that isn't available offline).
        self.patcher_sig_details = patch(
            "system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.get_signatory_details",
            return_value=[],
        )
        self.patcher_sig_details.start()
        self.addCleanup(self.patcher_sig_details.stop)
        self.patcher_sig_history = patch(
            "system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.get_signatory_history",
            return_value=[],
        )
        self.patcher_sig_history.start()
        self.addCleanup(self.patcher_sig_history.stop)

        # Mock AuditLogMixin to avoid side-effects
        self.patcher_audit = patch("audit.mixins.AuditLogMixin.log_action", return_value=None)
        self.patcher_audit.start()
        self.addCleanup(self.patcher_audit.stop)

    def _create_grn(self, challan_no="CHN001", receive_date=None):
        """Create a DRAFT GRN via the API."""
        return self.client.post(
            "/api/inventory-management/receiving/grn/create/",
            {
                "purchase_order_id": str(self.po.pk),
                "warehouse_id": str(self.warehouse.pk),
                "challan_no": challan_no,
                "receive_date": (receive_date or TODAY).isoformat(),
            },
            format="json",
        )

    def _add_line(self, grn_id, qty="50.000"):
        return self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/lines/add/",
            {
                "po_line_item_id": str(self.po_line.pk),
                "received_quantity": qty,
            },
            format="json",
        )


# ─────────────────────────────────────────────────────────────────────────────
# 1. GRN CRUD
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNCRUD(GRNWorkflowBase):

    def test_01_create_grn_success(self):
        """POST create → 201, grn_no auto-generated, status=DRAFT."""
        resp = self._create_grn()
        self.assertEqual(resp.status_code, 201)
        data = resp.data["data"]
        self.assertEqual(data["status"], GoodsReceiptNoteStatus.DRAFT)
        self.assertTrue(data["grn_no"])
        self.assertIn("GRN", data["grn_no"])

    def test_02_create_grn_wrong_po_status(self):
        """Creating GRN against a DRAFT PO returns 400."""
        draft_po = PurchaseOrder(
            company=self.company,
            po_no="GRN-DRAFT-PO-001",
            supplier=self.supplier,
            purchase_currency=self.currency,
            exchange_currency=self.currency,
            purchaser=self.employee,
            created_by=self.employee,
            expected_delivery_date=TOMORROW,
            delivery_address="Test",
            status=PurchaseOrderStatusChoices.DRAFT,
        )
        draft_po.save()
        resp = self.client.post(
            "/api/inventory-management/receiving/grn/create/",
            {"purchase_order_id": str(draft_po.pk), "warehouse_id": str(self.warehouse.pk),
             "challan_no": "CHN-DRAFT", "receive_date": TODAY.isoformat()},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_03_list_grns(self):
        """GET fetch returns paginated GRN list."""
        self._create_grn(challan_no="CHN-LIST-01")
        resp = self.client.get(
            f"/api/inventory-management/receiving/grn/fetch/?company_id={self.company.id}")
        self.assertIn(resp.status_code, [200])

    def test_04_get_grn_detail(self):
        """GET detail returns full GRN."""
        resp = self._create_grn(challan_no="CHN-DETAIL-01")
        grn_id = resp.data["data"]["id"]
        resp = self.client.get(f"/api/inventory-management/receiving/grn/{grn_id}/detail/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["data"]["id"], grn_id)

    def test_05_update_grn_header(self):
        """PATCH update on DRAFT GRN changes remarks."""
        resp = self._create_grn(challan_no="CHN-UPDATE-01")
        grn_id = resp.data["data"]["id"]
        resp = self.client.patch(
            f"/api/inventory-management/receiving/grn/{grn_id}/update/",
            {"remarks": "Updated via test"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["data"]["remarks"], "Updated via test")

    def test_06_delete_draft_grn(self):
        """DELETE on DRAFT GRN returns 200 and removes it."""
        resp = self._create_grn(challan_no="CHN-DEL-01")
        grn_id = resp.data["data"]["id"]
        resp = self.client.delete(f"/api/inventory-management/receiving/grn/{grn_id}/delete/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(GoodsReceiptNote.objects.filter(pk=grn_id).exists())

    def test_07_delete_non_draft_blocked(self):
        """DELETE on a non-DRAFT GRN returns 400."""
        resp = self._create_grn(challan_no="CHN-DEL-02")
        grn_id = resp.data["data"]["id"]
        # Move the GRN out of DRAFT (receive-to-quarantine submits straight to approval)
        self._add_line(grn_id)
        GoodsReceiptNote.objects.filter(pk=grn_id).update(
            status=GoodsReceiptNoteStatus.PENDING_APPROVAL
        )

        resp = self.client.delete(f"/api/inventory-management/receiving/grn/{grn_id}/delete/")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(GoodsReceiptNote.objects.filter(pk=grn_id).exists())


# ─────────────────────────────────────────────────────────────────────────────
# 2. GRN Line Items
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNLineItems(GRNWorkflowBase):

    def setUp(self):
        super().setUp()
        resp = self._create_grn(challan_no="CHN-LINE-BASE")
        self.grn_id = resp.data["data"]["id"]

    def test_08_add_line_item(self):
        """POST lines/add returns 201, line created."""
        resp = self._add_line(self.grn_id, qty="30.000")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["data"]["received_quantity"], "30.000")

    def test_09_add_line_exceeds_ordered_qty(self):
        """Adding a line with qty > PO line ordered_quantity returns 400."""
        resp = self._add_line(self.grn_id, qty="999.000")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("exceed", str(resp.data).lower())

    def test_10_duplicate_line_item_blocked(self):
        """Adding the same PO line twice to a GRN returns 400."""
        self._add_line(self.grn_id, qty="10.000")
        resp = self._add_line(self.grn_id, qty="5.000")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("already exists", str(resp.data).lower())

    def test_11_update_line_item(self):
        """PATCH line update changes received_quantity."""
        add_resp = self._add_line(self.grn_id, qty="20.000")
        line_id = add_resp.data["data"]["id"]
        resp = self.client.patch(
            f"/api/inventory-management/receiving/grn/{self.grn_id}/lines/{line_id}/update/",
            {"received_quantity": "25.000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["data"]["received_quantity"], "25.000")

    def test_12_delete_line_item(self):
        """DELETE line from DRAFT GRN removes it."""
        add_resp = self._add_line(self.grn_id, qty="15.000")
        line_id = add_resp.data["data"]["id"]
        resp = self.client.delete(
            f"/api/inventory-management/receiving/grn/{self.grn_id}/lines/{line_id}/delete/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(GoodsReceiptNoteLineItem.objects.filter(pk=line_id).exists())

    def test_13_line_modification_blocked_after_submit(self):
        """Lines cannot be modified after GRN leaves DRAFT state."""
        add_resp = self._add_line(self.grn_id, qty="20.000")
        line_id = add_resp.data["data"]["id"]
        GoodsReceiptNote.objects.filter(pk=self.grn_id).update(
            status=GoodsReceiptNoteStatus.PENDING_APPROVAL
        )

        # Attempt to update line after the GRN leaves DRAFT
        resp = self.client.patch(
            f"/api/inventory-management/receiving/grn/{self.grn_id}/lines/{line_id}/update/",
            {"received_quantity": "25.000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Lifecycle state transitions
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNLifecycle(GRNWorkflowBase):

    def test_14_inline_inspection_endpoints_removed(self):
        """Inline GRN inspection has been removed — submit-inspection / inspect routes 404.

        Inspection now lives in the standalone QC Inspection module (receive-to-quarantine):
        an approved GRN books goods into QUARANTINE and QC dispositions them afterwards.
        """
        resp = self._create_grn(challan_no="CHN-INSP-01")
        grn_id = resp.data["data"]["id"]
        self._add_line(grn_id)

        resp = self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/submit-inspection/",
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/inspect/",
            {"lines": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.DRAFT)

    def test_15_submit_approval_no_lines_blocked(self):
        """Submitting a GRN with no line items for approval returns 400."""
        resp = self._create_grn(challan_no="CHN-NOLINE-01")
        grn_id = resp.data["data"]["id"]
        resp = self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/submit-approval/",
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_19_reject_grn_from_draft(self):
        """GRN DRAFT → REJECTED."""
        resp = self._create_grn(challan_no="CHN-REJ-01")
        grn_id = resp.data["data"]["id"]
        self._add_line(grn_id)
        resp = self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/reject/",
            {"rejection_reason": "Goods damaged in transit"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.REJECTED)
        self.assertEqual(grn.rejection_reason, "Goods damaged in transit")

    def test_20_submit_for_approval(self):
        """GRN DRAFT → PENDING_APPROVAL when signatory engine exists (receive-to-quarantine)."""
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
        from django.contrib.contenttypes.models import ContentType
        ct = ContentType.objects.get_for_model(GoodsReceiptNote)
        engine, _ = ERPSignatoryEngine.objects.get_or_create(
            task_content_type=ct,
            company=self.company,
            defaults={"is_active": True},
        )
        layer, _ = ERPSignatoryLayer.objects.get_or_create(
            engine=engine, layer_number=1,
            defaults={"name": "GRN Approval Layer"},
        )
        layer.signatories.add(self.employee)

        resp = self._create_grn(challan_no="CHN-APPR-01")
        grn_id = resp.data["data"]["id"]
        self._add_line(grn_id)
        resp = self.client.post(
            f"/api/inventory-management/receiving/grn/{grn_id}/submit-approval/",
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.PENDING_APPROVAL)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Approval Cascade (service-level test)
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNApprovalCascade(GRNWorkflowBase):
    """
    Tests the full downstream effects when a GRN is approved.
    Calls _execute_approval_cascade directly with a mocked journal service
    to focus on stock, PO, and payable effects.
    """

    def _build_grn_ready_for_approval(self, challan_suffix="", received_qty="50.000", accepted_qty="50.000"):
        """Create a GRN in INSPECTED state ready for approval cascade."""
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po,
            warehouse=self.warehouse,
            challan_no=f"CHN-CASC-{challan_suffix}",
            receive_date=TODAY,
            received_by=self.employee,
            created_by=self.employee,
            status=GoodsReceiptNoteStatus.INSPECTED,
            inspected_by=self.employee,
        )
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn,
            line_no=1,
            po_line_item=self.po_line,
            received_quantity=Decimal(received_qty),
            accepted_quantity=Decimal(accepted_qty),
            rejected_quantity=Decimal("0"),
            created_by=self.employee,
        )
        return grn

    def _make_fake_journal_entry(self):
        """Create a minimal JournalEntry for FK references."""
        return JournalEntry.objects.create(
            company=self.company,
            journal=self.grn_journal,
            date=TODAY,
            period=self.fiscal_period,
            currency=self.currency,
            status="POSTED",
            external_id=f"test-je-{JournalEntry.objects.count()}",
        )

    def test_21_stock_ledger_created_on_approval(self):
        """Approval cascade creates InventoryStockLedger entry for each accepted line."""
        grn = self._build_grn_ready_for_approval("STOCK-01", "60.000", "60.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(
            svc._journal_service, "post_grn_journal",
            return_value=(fake_je, Decimal("30000.000"))
        ):
            svc._execute_approval_cascade(grn, self.employee)

        ledgers = InventoryStockLedger.objects.filter(grn=grn)
        self.assertEqual(ledgers.count(), 1)
        ledger = ledgers.first()
        self.assertEqual(ledger.quantity_in, Decimal("60.000"))
        self.assertEqual(ledger.quantity_out, Decimal("0"))
        self.assertEqual(ledger.movement_type, "QC_RECEIPT_QUARANTINE")
        self.assertEqual(ledger.stock_status, "QUARANTINE")
        self.assertFalse(ledger.is_reversal)

    def test_22_warehouse_balance_updated_on_approval(self):
        """Approval cascade upserts WarehouseStockBalance with weighted average."""
        grn = self._build_grn_ready_for_approval("BAL-01", "40.000", "40.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("20000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        balance = WarehouseStockBalance.objects.get(item=self.item, warehouse=self.warehouse)
        self.assertEqual(balance.quantity, Decimal("40.000"))
        self.assertGreater(balance.average_unit_cost, Decimal("0"))

    def test_23_po_received_qty_updated_on_approval(self):
        """Approval cascade increments PO line received_quantity."""
        # Reset PO line received_quantity to 0
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))

        grn = self._build_grn_ready_for_approval("PO-UPD-01", "30.000", "30.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("15000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.received_quantity, Decimal("30.000"))

    def test_24_po_status_partially_received(self):
        """PO becomes PARTIALLY_RECEIVED when only some lines are received."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        # Approve GRN for 50 of 100 ordered → PARTIALLY_RECEIVED
        grn = self._build_grn_ready_for_approval("PART-01", "50.000", "50.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.PARTIALLY_RECEIVED)

    def test_25_po_status_fully_received(self):
        """PO becomes FULLY_RECEIVED when all ordered quantity is received."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        # Approve GRN for full 100 units → FULLY_RECEIVED
        grn = self._build_grn_ready_for_approval("FULL-01", "100.000", "100.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("50000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.FULLY_RECEIVED)

    def test_26_purchase_payable_record_created(self):
        """Approval cascade creates PurchasePayableRecord with OUTSTANDING status."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        grn = self._build_grn_ready_for_approval("PAY-01", "50.000", "50.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        payable = PurchasePayableRecord.objects.get(grn=grn)
        self.assertEqual(payable.status, PayableStatus.OUTSTANDING)
        self.assertTrue(payable.is_system_created)
        self.assertEqual(payable.supplier, self.supplier)
        self.assertGreater(payable.total_amount, Decimal("0"))

    def test_27_payable_line_items_created(self):
        """Approval cascade creates PurchasePayableLineItem for each accepted GRN line."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        grn = self._build_grn_ready_for_approval("PAY-LI-01", "50.000", "50.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        payable = PurchasePayableRecord.objects.get(grn=grn)
        self.assertEqual(payable.line_items.count(), 1)

    def test_28_grn_status_approved_after_cascade(self):
        """GRN status becomes APPROVED after cascade."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        grn = self._build_grn_ready_for_approval("STATUS-01", "50.000", "50.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.APPROVED)
        self.assertIsNotNone(grn.approved_by)
        self.assertIsNotNone(grn.approved_at)

    def test_29_journal_linked_to_stock_ledger(self):
        """After cascade, InventoryStockLedger entries are linked to the journal entry."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        grn = self._build_grn_ready_for_approval("JLINK-01", "50.000", "50.000")
        fake_je = self._make_fake_journal_entry()

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()

        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000.000"))):
            svc._execute_approval_cascade(grn, self.employee)

        ledger = InventoryStockLedger.objects.get(grn=grn)
        self.assertEqual(ledger.journal_entry_id, fake_je.pk)


# ─────────────────────────────────────────────────────────────────────────────
# 5. GRN Reversal
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNReversal(GRNWorkflowBase):
    """Tests the full reversal flow — all cascade effects must be undone."""

    def _approve_grn(self, challan_suffix, received_qty="50.000", accepted_qty="50.000"):
        """Helper: build + approve a GRN, return the GRN instance."""
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po,
            warehouse=self.warehouse,
            challan_no=f"CHN-REV-{challan_suffix}",
            receive_date=TODAY,
            received_by=self.employee,
            created_by=self.employee,
            status=GoodsReceiptNoteStatus.INSPECTED,
            inspected_by=self.employee,
        )
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal(received_qty),
            accepted_quantity=Decimal(accepted_qty),
            created_by=self.employee,
        )
        fake_je = JournalEntry.objects.create(
            company=self.company,
            journal=self.grn_journal,
            date=TODAY,
            period=self.fiscal_period,
            currency=self.currency,
            status="POSTED",
            external_id=f"rev-je-{grn.pk}",
        )

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()
        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je, Decimal("25000"))):
            svc._execute_approval_cascade(grn, self.employee)

        grn.refresh_from_db()
        return grn

    def test_30_reverse_via_api(self):
        """POST reverse on APPROVED GRN returns 200."""
        grn = self._approve_grn("API-01")
        # The fixture voucher has no lines; its (submitted) reversal is covered in test_po_costing_flow.
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal"):
            resp = self.client.post(
                f"/api/inventory-management/receiving/grn/{grn.pk}/reverse/",
                {"reversal_reason": "Wrong goods received"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200)

    def test_31_stock_ledger_reversal_entry_created(self):
        """Reversal creates REVERSAL_RECEIPT ledger entry for each original line."""
        grn = self._approve_grn("STOCK-REV-01")
        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-reversal-je")):
            GRNApprovalService().reverse(grn, self.employee, reason="Test reversal")

        reversal_ledgers = InventoryStockLedger.objects.filter(grn=grn, is_reversal=True)
        self.assertEqual(reversal_ledgers.count(), 1)
        self.assertEqual(reversal_ledgers.first().movement_type, "REVERSAL_RECEIPT")
        self.assertGreater(reversal_ledgers.first().quantity_out, Decimal("0"))

    def test_32_warehouse_balance_decremented_on_reversal(self):
        """Reversal reduces WarehouseStockBalance."""
        grn = self._approve_grn("BAL-REV-01", received_qty="40.000", accepted_qty="40.000")
        balance_before = WarehouseStockBalance.objects.get(item=self.item, warehouse=self.warehouse)
        qty_before = balance_before.quantity

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-rev-je")):
            GRNApprovalService().reverse(grn, self.employee, reason="Test")

        balance_before.refresh_from_db()
        self.assertEqual(balance_before.quantity, qty_before - Decimal("40.000"))

    def test_33_po_received_qty_decremented_on_reversal(self):
        """Reversal decrements PO line received_quantity."""
        grn = self._approve_grn("PO-REV-01", received_qty="30.000", accepted_qty="30.000")
        self.po_line.refresh_from_db()
        received_before = self.po_line.received_quantity

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-rev-je")):
            GRNApprovalService().reverse(grn, self.employee, reason="Test")

        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.received_quantity, received_before - Decimal("30.000"))

    def test_34_payable_status_reversed(self):
        """Reversal marks PurchasePayableRecord as REVERSED."""
        grn = self._approve_grn("PAY-REV-01")
        payable = PurchasePayableRecord.objects.get(grn=grn)
        self.assertEqual(payable.status, PayableStatus.OUTSTANDING)

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-rev-je")):
            GRNApprovalService().reverse(grn, self.employee, reason="Test")

        payable.refresh_from_db()
        self.assertEqual(payable.status, PayableStatus.REVERSED)

    def test_35_grn_is_reversed_flag_set(self):
        """After reversal, GRN.is_reversed=True, status stays APPROVED."""
        grn = self._approve_grn("FLAG-REV-01")

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-rev-je")):
            GRNApprovalService().reverse(grn, self.employee, reason="Test")

        grn.refresh_from_db()
        self.assertTrue(grn.is_reversed)
        self.assertEqual(grn.status, GoodsReceiptNoteStatus.APPROVED)

    def test_36_cannot_reverse_twice(self):
        """Reversing an already-reversed GRN raises ValidationError."""
        from django.core.exceptions import ValidationError
        grn = self._approve_grn("TWICE-REV-01")

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="fake-rev-je")):
            svc.reverse(grn, self.employee, reason="First reversal")

        grn.refresh_from_db()
        with self.assertRaises(ValidationError):
            with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                       return_value=MagicMock(pk="fake-rev-je2")):
                svc.reverse(grn, self.employee, reason="Second reversal")

    def test_37_reverse_insufficient_stock_blocked(self):
        """Reversing when stock balance < original GRN qty raises ValidationError."""
        from django.core.exceptions import ValidationError
        grn = self._approve_grn("INSUF-REV-01", received_qty="50.000", accepted_qty="50.000")

        # Manually drain the balance below the GRN qty
        WarehouseStockBalance.objects.filter(item=self.item, warehouse=self.warehouse).update(
            quantity=Decimal("10.000")
        )

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        svc = GRNApprovalService()
        with self.assertRaises(ValidationError) as ctx:
            with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                       return_value=MagicMock()):
                svc.reverse(grn, self.employee, reason="Test")

        self.assertIn("Insufficient", str(ctx.exception))


# ─────────────────────────────────────────────────────────────────────────────
# 6. Partial delivery scenario
# ─────────────────────────────────────────────────────────────────────────────

class TestGRNPartialDelivery(GRNWorkflowBase):

    def test_38_two_grns_partial_then_full(self):
        """
        Two GRNs on the same PO:
        - GRN-1: 60 units → PO → PARTIALLY_RECEIVED
        - GRN-2: remaining 40 units → PO → FULLY_RECEIVED
        """
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(received_quantity=Decimal("0"))
        fake_je1 = JournalEntry.objects.create(
            company=self.company, journal=self.grn_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id="partial-je-1",
        )
        fake_je2 = JournalEntry.objects.create(
            company=self.company, journal=self.grn_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id="partial-je-2",
        )

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService

        # GRN-1: 60 units
        grn1 = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse,
            challan_no="CHN-PART-001", receive_date=TODAY,
            received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.INSPECTED, inspected_by=self.employee,
        )
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn1, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal("60"), accepted_quantity=Decimal("60"),
            created_by=self.employee,
        )
        svc = GRNApprovalService()
        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je1, Decimal("30000"))):
            svc._execute_approval_cascade(grn1, self.employee)

        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.PARTIALLY_RECEIVED)

        # GRN-2: remaining 40 units
        grn2 = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse,
            challan_no="CHN-PART-002", receive_date=TODAY,
            received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.INSPECTED, inspected_by=self.employee,
        )
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn2, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal("40"), accepted_quantity=Decimal("40"),
            created_by=self.employee,
        )
        with patch.object(svc._journal_service, "post_grn_journal",
                          return_value=(fake_je2, Decimal("20000"))):
            svc._execute_approval_cascade(grn2, self.employee)

        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.FULLY_RECEIVED)

        # Cumulative stock balance = 100
        balance = WarehouseStockBalance.objects.get(item=self.item, warehouse=self.warehouse)
        self.assertEqual(balance.quantity, Decimal("100.000"))

    def test_39_grn_line_exceeds_remaining_qty(self):
        """
        Cannot add a GRN line item when received_qty > remaining (ordered - already received).
        """
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            received_quantity=Decimal("90.000")
        )
        resp = self._create_grn(challan_no="CHN-EXCEED-01")
        grn_id = resp.data["data"]["id"]
        # Try to receive 20 when only 10 remain
        resp = self._add_line(grn_id, qty="20.000")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("exceed", str(resp.data).lower())
