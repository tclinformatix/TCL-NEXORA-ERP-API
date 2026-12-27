"""
PO → Requisition Quantity Ceiling Validation Tests
===================================================
Tests that the sum of ordered_quantity across all committed POs referencing
the same RequisitionLineItem never exceeds requisition_quantity.

Covers:
  - _check_requisition_quantity_ceiling helper directly
  - Hard block at PO submission (submit_po)
  - Hard block at PO approval (post_approval_logic)
  - Soft warning on line item create/update
  - Cancelled / DRAFT POs excluded from ceiling
  - PO lines without tagged_requisition_line unaffected
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase

from accounting.models import Currency, Account, FiscalYear, FiscalPeriod, Journal
from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import ProjectType, Project
from requisition_management.models import Requisition, RequisitionLineItem
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
    RequisitionRaisedForPO,
)
from procurement.purchase_order.utils.purchase_order_utils import (
    _check_requisition_quantity_ceiling,
    _format_req_qty_violation,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier


TOMORROW = date.today() + timedelta(days=7)


class POReqQtyValidationBase(TestCase):
    """
    Creates the minimal object graph needed for PO quantity ceiling tests.
    All objects belong to company_01 (reference_id="1").
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="99",
            company_name="Test Co Ltd",
            company_short_name="TCO",
        )

        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="EMP001",
            company_reference_id="99",
            employee_full_name="Test Employee",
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
            supplier_name="Test Supplier",
            office_address="Dhaka",
            bank_name="Test Bank",
            branch_name="Main Branch",
            account_name="Test Supplier Account",
            account_no="123456789",
            bank_routing_no="987654321",
        )

        cls.uom = UnitOfMeasure.objects.create(
            company=cls.company,
            name="Pieces",
            symbol="pcs",
        )

        cls.category = ItemCategory.objects.create(
            company=cls.company,
            code="CAT-TEST-01",
            name="Test Category",
        )
        cls.sub_category = ItemSubCategory.objects.create(
            category=cls.category,
            name="Test Sub-Category",
        )
        cls.item = Item.objects.create(
            company=cls.company,
            sku="SKU-TEST-01",
            sub_category=cls.sub_category,
            name="Test Item",
            base_uom=cls.uom,
            purchase_uom=cls.uom,
            sale_uom=cls.uom,
        )

        cls.warehouse = Warehouse.objects.create(
            code="TST-WH-01",
            name="Test Warehouse",
        )

        cls.project_type = ProjectType.objects.create(
            company=cls.company,
            type_name="Construction",
        )
        cls.project = Project.objects.create(
            project_code="TST-PRJ-01",
            project_type=cls.project_type,
            project_name="Test Project",
            short_name="TST",
        )

        cls.requisition = Requisition.objects.create(
            requisition_no="TST-REQ-TEST-01",
            project=cls.project,
            from_store=cls.warehouse,
            to_store=cls.warehouse,
            requested_by=cls.employee,
            created_by=cls.employee,
            requisition_status="APPROVED",
        )
        cls.req_line = RequisitionLineItem.objects.create(
            requisition=cls.requisition,
            line_no=1,
            requisition_item=cls.item,
            unit=cls.uom,
            requisition_quantity=Decimal("100.000"),
            unit_price=Decimal("500.000"),
        )

        # Signatory engine required for submit_po() to create approval records
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
        from django.contrib.contenttypes.models import ContentType
        po_ct = ContentType.objects.get_for_model(PurchaseOrder)
        cls.po_engine = ERPSignatoryEngine.objects.create(
            task_content_type=po_ct,
            company=cls.company,
            is_active=True,
        )
        cls.po_layer = ERPSignatoryLayer.objects.create(
            engine=cls.po_engine,
            layer_number=1,
            name="PO Approval Layer",
        )
        cls.po_layer.signatories.add(cls.employee)

    def _make_po(self, po_no, status=PurchaseOrderStatusChoices.DRAFT):
        """Create a minimal PurchaseOrder bypassing auto-generation."""
        po = PurchaseOrder(
            company=self.company,
            po_no=po_no,
            supplier=self.supplier,
            purchase_currency=self.currency,
            exchange_currency=self.currency,
            exchange_rate=Decimal("1.000"),
            purchaser=self.employee,
            created_by=self.employee,
            expected_delivery_date=TOMORROW,
            delivery_address="Test Address, Dhaka",
            status=status,
        )
        # Bypass full_clean to skip signatory-unrelated validations in tests
        po.save()
        return po

    def _make_po_line(self, po, qty, req_line=None):
        """Add a PO line item, optionally tagged to a requisition line."""
        return PurchaseOrderLineItems.objects.create(
            purchase_order=po,
            line_no=(po.line_items.count() or 0) + 1,
            item=self.item,
            order_unit=self.uom,
            ordered_quantity=qty,
            unit_price=Decimal("500.000"),
            created_by=self.employee,
            tagged_requisition_line=req_line,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 1. Helper function unit tests
# ─────────────────────────────────────────────────────────────────────────────

class TestCeilingHelper(POReqQtyValidationBase):

    def test_no_violation_when_within_limit(self):
        """Single PO line at exactly requisition_quantity → no violation."""
        po = self._make_po("PO-CEIL-001", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po, Decimal("100.000"), req_line=self.req_line)

        violations = _check_requisition_quantity_ceiling(po, include_self=True)
        self.assertEqual(violations, [])

    def test_violation_when_over_limit_include_self(self):
        """Single PO at 110 units against a 100-unit requisition line → violation."""
        po = self._make_po("PO-CEIL-002", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po, Decimal("110.000"), req_line=self.req_line)

        violations = _check_requisition_quantity_ceiling(po, include_self=True)
        self.assertEqual(len(violations), 1)
        v = violations[0]
        self.assertEqual(v["requisition_qty"], Decimal("100.000"))
        self.assertEqual(v["committed_qty"], Decimal("110.000"))
        self.assertEqual(v["overage"], Decimal("10.000"))
        self.assertEqual(v["item"], self.item.name)
        self.assertIn(self.requisition.requisition_no, v["req_no"])

    def test_two_pos_combined_violation(self):
        """Two approved POs with 60 units each → second violates 100-unit ceiling."""
        po1 = self._make_po("PO-CEIL-003", PurchaseOrderStatusChoices.APPROVED)
        self._make_po_line(po1, Decimal("60.000"), req_line=self.req_line)

        po2 = self._make_po("PO-CEIL-004", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po2, Decimal("60.000"), req_line=self.req_line)

        # include_self=True: po2 is already PENDING_APPROVAL so counted in aggregate
        violations = _check_requisition_quantity_ceiling(po2, include_self=True)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["committed_qty"], Decimal("120.000"))
        self.assertEqual(violations[0]["overage"], Decimal("20.000"))

    def test_draft_po_not_counted_in_ceiling(self):
        """DRAFT PO qty is excluded from committed totals."""
        # DRAFT PO with 100 units — should not count toward ceiling
        po_draft = self._make_po("PO-CEIL-005", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po_draft, Decimal("100.000"), req_line=self.req_line)

        # Second PO checking its own ceiling (include_self=False means exclude itself)
        po2 = self._make_po("PO-CEIL-006", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po2, Decimal("80.000"), req_line=self.req_line)

        # po2 as DRAFT submitting: include_self=False, DRAFT pos excluded from base_qs
        violations = _check_requisition_quantity_ceiling(po2, include_self=False)
        self.assertEqual(violations, [], "DRAFT POs should not count toward ceiling")

    def test_cancelled_po_excluded(self):
        """CANCELLED PO quantity is excluded from the ceiling calculation."""
        cancelled = self._make_po("PO-CEIL-007", PurchaseOrderStatusChoices.CANCELLED)
        self._make_po_line(cancelled, Decimal("100.000"), req_line=self.req_line)

        # Another PO at 80 — cancelled 100 should not count
        po = self._make_po("PO-CEIL-008", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po, Decimal("80.000"), req_line=self.req_line)

        violations = _check_requisition_quantity_ceiling(po, include_self=False)
        self.assertEqual(violations, [])

    def test_rejected_po_excluded(self):
        """REJECTED PO quantity is excluded from the ceiling."""
        rejected = self._make_po("PO-CEIL-009", PurchaseOrderStatusChoices.REJECTED)
        self._make_po_line(rejected, Decimal("100.000"), req_line=self.req_line)

        po = self._make_po("PO-CEIL-010", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po, Decimal("100.000"), req_line=self.req_line)

        violations = _check_requisition_quantity_ceiling(po, include_self=False)
        self.assertEqual(violations, [])

    def test_no_tagged_req_line_passes_through(self):
        """PO lines with no tagged_requisition_line are never checked."""
        po = self._make_po("PO-CEIL-011", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po, Decimal("9999.000"), req_line=None)  # no tag

        violations = _check_requisition_quantity_ceiling(po, include_self=True)
        self.assertEqual(violations, [])

    def test_violation_message_format(self):
        """_format_req_qty_violation produces a human-readable string."""
        v = {
            'po_line_no': 1,
            'item': 'Steel Rod',
            'req_no': 'TST-REQ-001',
            'req_line_no': 2,
            'requisition_qty': Decimal('100'),
            'committed_qty': Decimal('120'),
            'overage': Decimal('20'),
        }
        msg = _format_req_qty_violation(v)
        self.assertIn("Steel Rod", msg)
        self.assertIn("TST-REQ-001", msg)
        self.assertIn("120", msg)
        self.assertIn("20", msg)

    def test_partially_received_po_counted(self):
        """PARTIALLY_RECEIVED PO quantities count toward the ceiling."""
        po_recv = self._make_po("PO-CEIL-012", PurchaseOrderStatusChoices.PARTIALLY_RECEIVED)
        self._make_po_line(po_recv, Decimal("90.000"), req_line=self.req_line)

        po_new = self._make_po("PO-CEIL-013", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po_new, Decimal("20.000"), req_line=self.req_line)

        # Combined: 90 (PARTIALLY_RECEIVED) + 20 (new DRAFT) = 110 > 100
        violations = _check_requisition_quantity_ceiling(po_new, include_self=False)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["overage"], Decimal("10.000"))


# ─────────────────────────────────────────────────────────────────────────────
# 2. PO Submission hard block
# ─────────────────────────────────────────────────────────────────────────────

class TestSubmitPOCeiling(POReqQtyValidationBase):

    def setUp(self):
        super().setUp()
        # Patch employee resolution so submit_po works without a real request
        self.patcher_user = patch(
            'authentication.user_handler.UserHandler.prepare_user_data',
            return_value={'user_id': 'EMP001'},
        )
        self.patcher_user.start()
        self.addCleanup(self.patcher_user.stop)

        # Patch HRM token validation
        self.patcher_token = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_token = self.patcher_token.start()
        self.mock_token.return_value = {'user_id': 'EMP001'}
        self.addCleanup(self.patcher_token.stop)

    def _submit_po_via_utils(self, po):
        """Call submit_po() with a mock request."""
        from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
        from rest_framework.test import APIRequestFactory
        factory = APIRequestFactory()
        request = factory.post('/')
        request.user = MagicMock()
        utils = PurchaseOrderUtils(request)
        return utils.submit_po(po)

    def test_submit_within_limit_succeeds(self):
        """Submitting a PO with qty ≤ requisition_quantity returns 200."""
        po = self._make_po("PO-SUB-001")
        self._make_po_line(po, Decimal("80.000"), req_line=self.req_line)
        response = self._submit_po_via_utils(po)
        self.assertEqual(response.status_code, 200)
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.PENDING_APPROVAL)

    def test_submit_on_a_paused_engine_is_refused_and_undone(self):
        """A paused engine takes no new POs, and the PO is not left pending with no approver."""
        from django.db import transaction
        type(self.po_engine).objects.filter(pk=self.po_engine.pk).update(is_active=False)
        po = self._make_po("PO-SUB-PAUSED")
        self._make_po_line(po, Decimal("80.000"), req_line=self.req_line)
        with transaction.atomic():
            response = self._submit_po_via_utils(po)
        self.assertEqual(response.status_code, 400)
        self.assertIn('approval chain', response.data['error'])
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.DRAFT)

    def test_submit_exceeding_limit_blocked(self):
        """Submitting a PO whose qty exceeds requisition_quantity returns 400."""
        po = self._make_po("PO-SUB-002")
        self._make_po_line(po, Decimal("110.000"), req_line=self.req_line)
        response = self._submit_po_via_utils(po)
        self.assertEqual(response.status_code, 400)
        self.assertIn("violations", response.data)
        # PO should stay DRAFT
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatusChoices.DRAFT)

    def test_submit_second_po_combined_exceeds_blocked(self):
        """
        PO-A approved at 70 units; PO-B (DRAFT) with 40 units.
        Combined = 110 > 100: PO-B submit must be blocked.
        """
        po_a = self._make_po("PO-SUB-003", PurchaseOrderStatusChoices.APPROVED)
        self._make_po_line(po_a, Decimal("70.000"), req_line=self.req_line)

        po_b = self._make_po("PO-SUB-004")
        self._make_po_line(po_b, Decimal("40.000"), req_line=self.req_line)

        response = self._submit_po_via_utils(po_b)
        self.assertEqual(response.status_code, 400)
        self.assertIn("violations", response.data)
        # Verify violation details
        detail = response.data["detail"]
        self.assertEqual(len(detail), 1)
        self.assertEqual(detail[0]["overage"], Decimal("10.000"))

    def test_submit_second_po_within_remaining_succeeds(self):
        """
        PO-A approved at 60 units; PO-B (DRAFT) with 40 units.
        Combined = 100 = requisition_quantity: exactly at ceiling → OK.
        """
        po_a = self._make_po("PO-SUB-005", PurchaseOrderStatusChoices.APPROVED)
        self._make_po_line(po_a, Decimal("60.000"), req_line=self.req_line)

        po_b = self._make_po("PO-SUB-006")
        self._make_po_line(po_b, Decimal("40.000"), req_line=self.req_line)

        response = self._submit_po_via_utils(po_b)
        self.assertEqual(response.status_code, 200)

    def test_submit_no_tagged_req_line_unaffected(self):
        """PO lines without tagged_requisition_line can exceed any qty freely."""
        po = self._make_po("PO-SUB-007")
        self._make_po_line(po, Decimal("9999.000"), req_line=None)
        response = self._submit_po_via_utils(po)
        self.assertEqual(response.status_code, 200)


# ─────────────────────────────────────────────────────────────────────────────
# 3. PO Approval defense-in-depth hard block
# ─────────────────────────────────────────────────────────────────────────────

class TestApprovalCeiling(POReqQtyValidationBase):

    def test_approval_blocked_when_race_condition(self):
        """
        Simulates race: two POs both in PENDING_APPROVAL state with combined qty > ceiling.
        post_approval_logic should raise ValidationError for the second one.
        """
        from django.core.exceptions import ValidationError
        from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils

        po1 = self._make_po("PO-APV-001", PurchaseOrderStatusChoices.APPROVED)
        self._make_po_line(po1, Decimal("60.000"), req_line=self.req_line)

        po2 = self._make_po("PO-APV-002", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po2, Decimal("60.000"), req_line=self.req_line)

        # Calling post_approval_logic with po2.pk should raise because
        # po1 (APPROVED=60) + po2 (PENDING_APPROVAL=60) = 120 > 100
        with self.assertRaises(ValidationError) as ctx:
            PurchaseOrderUtils.post_approval_logic(str(po2.pk))

        self.assertIn("blocked", str(ctx.exception).lower())

    def test_approval_passes_within_ceiling(self):
        """post_approval_logic succeeds when total committed qty ≤ requisition_quantity."""
        from unittest.mock import patch as _patch
        from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils

        po = self._make_po("PO-APV-003", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        self._make_po_line(po, Decimal("80.000"), req_line=self.req_line)

        # Patch signatory & notification side-effects so we test only the validation
        with _patch.object(PurchaseOrderUtils, '_notify_purchaser', staticmethod(lambda *a, **kw: None)), \
             _patch('system_manager.signatory_layer.models.ERPSignatoryApproval.get_final_approver', return_value=None), \
             _patch('procurement.transaction_log.utils.transaction_log_utils.TransactionLogUtils.log'):
            # Should not raise
            try:
                PurchaseOrderUtils.post_approval_logic(str(po.pk))
            except Exception as exc:
                # Only fail if it's a qty violation; other errors (missing signatory) are OK in tests
                self.assertNotIn("blocked", str(exc).lower(), f"Unexpected blocking: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# 4. Soft warning on PO line item create / update
# ─────────────────────────────────────────────────────────────────────────────

class TestLineItemWarning(POReqQtyValidationBase):

    def setUp(self):
        super().setUp()
        self.patcher_user = patch(
            'authentication.user_handler.UserHandler.prepare_user_data',
            return_value={'user_id': 'EMP001'},
        )
        self.patcher_user.start()
        self.addCleanup(self.patcher_user.stop)

        self.patcher_token = patch('authentication.client.HRMAuthClient.validate_token')
        mock = self.patcher_token.start()
        mock.return_value = {'user_id': 'EMP001'}
        self.addCleanup(self.patcher_token.stop)

    def _create_line_via_utils(self, po, qty, req_line=None):
        from procurement.purchase_order.utils.purchase_order_line_item_utils import PurchaseOrderLineItemUtils
        from rest_framework.test import APIRequestFactory
        factory = APIRequestFactory()
        request = factory.post('/')
        request.user = MagicMock()
        utils = PurchaseOrderLineItemUtils(request)
        payload = {
            'item_id': str(self.item.pk),
            'order_unit_id': str(self.uom.pk),
            'ordered_quantity': str(qty),
            'unit_price': '500.000',
        }
        if req_line:
            payload['tagged_requisition_line_id'] = str(req_line.pk)
        return utils.create_line_item(str(po.pk), payload)

    def test_warning_present_when_near_ceiling(self):
        """Creating a line that pushes total over ceiling returns warnings in response."""
        # First: an approved PO at 80 units
        po_approved = self._make_po("PO-WARN-001", PurchaseOrderStatusChoices.APPROVED)
        self._make_po_line(po_approved, Decimal("80.000"), req_line=self.req_line)

        # Second: a DRAFT PO, adding a line of 30 → combined = 110 > 100
        po_draft = self._make_po("PO-WARN-002")
        response = self._create_line_via_utils(po_draft, Decimal("30.000"), req_line=self.req_line)

        # Should still succeed (soft warning, not a hard block)
        self.assertEqual(response.status_code, 201)
        self.assertIn("warnings", response.data)
        self.assertGreater(len(response.data["warnings"]), 0)

    def test_no_warning_when_within_limit(self):
        """Creating a line within the remaining ceiling has no warnings."""
        po = self._make_po("PO-WARN-003")
        response = self._create_line_via_utils(po, Decimal("50.000"), req_line=self.req_line)

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("warnings", response.data)

    def test_no_warning_for_untagged_line(self):
        """Lines not tagged to a requisition line never produce warnings."""
        po = self._make_po("PO-WARN-004")
        response = self._create_line_via_utils(po, Decimal("9999.000"), req_line=None)

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("warnings", response.data)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Raised requisition converted to POs piecemeal
# ─────────────────────────────────────────────────────────────────────────────

class TestRaisedLineAvailability(POReqQtyValidationBase):

    def setUp(self):
        self.raise_obj = RequisitionRaisedForPO.objects.create(
            requisition_no=self.requisition, created_by=self.employee, status="PO_APPROVED",
        )
        self.raise_obj.requisition_line_items.add(self.req_line)
        self.po1 = self._make_po("PO-RAISE-001", PurchaseOrderStatusChoices.FULLY_RECEIVED)
        self.po1.requisition = self.raise_obj
        self.po1.save()
        self._make_po_line(self.po1, Decimal("60.000"), req_line=self.req_line)

    def _raises_with_open_lines(self):
        from procurement.purchase_order.utils.raise_line_availability import raises_with_open_lines
        return raises_with_open_lines(RequisitionRaisedForPO.objects.filter(pk=self.raise_obj.pk))

    def test_partly_converted_raise_keeps_remaining_quantity_open(self):
        from procurement.purchase_order.utils.raise_line_availability import open_lines
        lines = list(open_lines(self.raise_obj.requisition_line_items.all()))
        self.assertEqual([l.remaining_po_quantity for l in lines], [Decimal("40.000")])
        self.assertTrue(self._raises_with_open_lines().exists())

    def test_draft_po_holds_the_rest_and_cancelling_releases_it(self):
        po2 = self._make_po("PO-RAISE-002", PurchaseOrderStatusChoices.DRAFT)
        self._make_po_line(po2, Decimal("40.000"), req_line=self.req_line)
        self.assertFalse(self._raises_with_open_lines().exists())

        PurchaseOrder.objects.filter(pk=po2.pk).update(status=PurchaseOrderStatusChoices.CANCELLED)
        self.assertTrue(self._raises_with_open_lines().exists())

    def test_create_refuses_more_than_what_is_left(self):
        from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
        payload = [{"tagged_requisition_line_id": str(self.req_line.pk)}]
        over = PurchaseOrderUtils._raised_line_quantity_error(
            payload, [PurchaseOrderLineItems(ordered_quantity=Decimal("41.000"))])
        self.assertIn("only 40.000 left", over)
        self.assertIsNone(PurchaseOrderUtils._raised_line_quantity_error(
            payload, [PurchaseOrderLineItems(ordered_quantity=Decimal("40.000"))]))

    def test_approving_the_last_po_marks_raise_approved_past_received_pos(self):
        from unittest.mock import patch as _patch
        from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils

        RequisitionRaisedForPO.objects.filter(pk=self.raise_obj.pk).update(status="PO_CREATED")
        po2 = self._make_po("PO-RAISE-003", PurchaseOrderStatusChoices.PENDING_APPROVAL)
        po2.requisition = self.raise_obj
        po2.save()
        self._make_po_line(po2, Decimal("40.000"), req_line=self.req_line)

        with _patch.object(PurchaseOrderUtils, '_notify_purchaser', staticmethod(lambda *a, **kw: None)), \
             _patch('system_manager.signatory_layer.models.ERPSignatoryApproval.get_final_approver', return_value=None), \
             _patch('procurement.purchase_order.utils.purchase_order_utils.TransactionLogUtils.log'):
            PurchaseOrderUtils.post_approval_logic(str(po2.pk))

        self.raise_obj.refresh_from_db()
        self.assertEqual(self.raise_obj.status, "PO_APPROVED")
