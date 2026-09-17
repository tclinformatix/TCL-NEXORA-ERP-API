"""
RequisitionRaisedForPO Uniqueness Enforcement Tests
====================================================
Uniqueness is per LINE ITEM, not per requisition (procurement migration 0019 dropped the
requisition-level constraint so a requisition can be raised a few lines at a time).
Validates that:
  1. First raise of an approved requisition always succeeds.
  2. Raising a line that an active raise already holds is blocked with a message naming
     the requisition, the raise and its status.
  3. Other lines of the same requisition can still be raised: appended to a PENDING raise,
     or a new raise when the existing one is locked (PO created).
  4. After cancelling the existing record a new raise is permitted.
  5. Different requisitions can independently be raised without conflict.
  6. The API view surfaces a proper 400 response with a human-readable message.

Run with:
    python manage.py test tests.procurement_management.test_requisition_raised_for_po_uniqueness
        --settings=nexora_erp.settings.test -v 2
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from rest_framework.test import APIClient, APIRequestFactory

from accounting.models import Currency
from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import ProjectType, Project
from requisition_management.models import Requisition, RequisitionLineItem
from procurement.purchase_order.models import RequisitionRaisedForPO
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


TOMORROW = date.today() + timedelta(days=7)


# ─────────────────────────────────────────────────────────────────────────────
# Shared base: minimal object graph
# ─────────────────────────────────────────────────────────────────────────────

class RaisedForPOBase(TestCase):
    """
    Creates the minimal object graph shared across all uniqueness tests.
    company_reference_id='88' is used to avoid collisions with other test suites.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="88",
            company_name="Uniqueness Test Co",
            company_short_name="UTC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="UTC-EMP-001",
            company_reference_id="88",
            employee_full_name="Test Employee",
            employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company,
            code="BDT_UTC",
            name="Bangladeshi Taka (UTC)",
            symbol="BDT",
        )
        cls.uom = UnitOfMeasure.objects.create(
            company=cls.company,
            name="Pieces UTC",
            symbol="pcs",
        )
        cls.category = ItemCategory.objects.create(
            company=cls.company,
            code="CAT-UTC-01",
            name="UTC Category",
        )
        cls.sub_category = ItemSubCategory.objects.create(
            category=cls.category,
            name="UTC Sub-Category",
        )
        cls.item = Item.objects.create(
            company=cls.company,
            sku="SKU-UTC-01",
            sub_category=cls.sub_category,
            name="UTC Test Item",
            base_uom=cls.uom,
            purchase_uom=cls.uom,
            sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(
            code="UTC-WH-01",
            name="UTC Warehouse",
        )
        cls.project_type = ProjectType.objects.create(
            company=cls.company,
            type_name="UTC Construction",
        )
        cls.project = Project.objects.create(
            project_code="UTC-PRJ-01",
            project_type=cls.project_type,
            project_name="UTC Test Project",
            short_name="UTC",
        )

    def _make_requisition(self, req_no, status="APPROVED", lines=1):
        req = Requisition.objects.create(
            requisition_no=req_no,
            project=self.project,
            from_store=self.warehouse,
            to_store=self.warehouse,
            requested_by=self.employee,
            created_by=self.employee,
            requisition_status=status,
        )
        for line_no in range(1, lines + 1):
            RequisitionLineItem.objects.create(
                requisition=req,
                line_no=line_no,
                requisition_item=self.item,
                unit=self.uom,
                requisition_quantity=Decimal("50.000"),
                unit_price=Decimal("100.000"),
            )
        return req

    def _make_utils(self):
        """Return a RequisitionRaisedForPOUtils instance with mocked auth."""
        from procurement.purchase_order.utils.requisition_raised_for_po_utils import (
            RequisitionRaisedForPOUtils,
        )
        factory = APIRequestFactory()
        request = factory.post("/")
        request.user = MagicMock()
        utils = RequisitionRaisedForPOUtils(request)
        return utils

    def _patch_auth(self):
        """Return a list of started patchers for the auth layer."""
        p1 = patch(
            "authentication.user_handler.UserHandler.prepare_user_data",
            return_value={"user_id": "UTC-EMP-001"},
        )
        p2 = patch(
            "authentication.client.HRMAuthClient.validate_token",
            return_value={
                "valid": True,
                "user_id": "UTC-EMP-001",
                "username": "utc_test_user",
                "email": "test@utc.com",
                "employee_id": "UTC-EMP-001",
                "company_reference_id": "88",
                "is_admin": False,
                "is_blocked": False,
                "is_verified": True,
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
                "permissions": [],
                "groups": [],
            },
        )
        p3 = patch(
            "system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company",
            return_value=(self.company, [self.company]),
        )
        return [p1.start(), p2.start(), p3.start()], [p1, p2, p3]

    def setUp(self):
        mocks, self._patchers = self._patch_auth()
        for p in self._patchers:
            self.addCleanup(p.stop)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Application-layer uniqueness enforcement (per line item)
# ─────────────────────────────────────────────────────────────────────────────

class TestRaiseForPOApplicationGuard(RaisedForPOBase):
    """Tests the select_for_update + ValidationError guard inside raise_for_po()."""

    def test_first_raise_succeeds(self):
        """A brand-new approved requisition can be raised for PO without error."""
        req = self._make_requisition("UTC-REQ-APP-001")
        utils = self._make_utils()
        result = utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        self.assertIsNotNone(result)
        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req).count(), 1)

    def test_second_raise_same_lines_blocked(self):
        """Raising the same line items twice is blocked; only one record exists."""
        req = self._make_requisition("UTC-REQ-APP-002")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        error_str = str(ctx.exception)
        self.assertIn("UTC-REQ-APP-002", error_str, "Error message must include the requisition number")
        self.assertIn("already been raised", error_str.lower())
        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req).count(), 1)

    def test_error_message_names_raise_and_status(self):
        """The message says which raise holds the line and its status, so the user knows what to do."""
        req = self._make_requisition("UTC-REQ-APP-003")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        existing = RequisitionRaisedForPO.objects.get(requisition_no=req)

        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        self.assertIn(existing.raise_no, str(ctx.exception))
        self.assertIn("(Pending)", str(ctx.exception))

    def test_other_lines_append_to_pending_raise(self):
        """A different line of the same requisition joins the existing PENDING raise."""
        req = self._make_requisition("UTC-REQ-APP-007", lines=2)
        line1, line2 = list(req.line_items.order_by("line_no"))
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": False, "line_item_ids": [str(line1.id)]})
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": False, "line_item_ids": [str(line2.id)]})

        raises = RequisitionRaisedForPO.objects.filter(requisition_no=req)
        self.assertEqual(raises.count(), 1)
        self.assertEqual(raises.first().requisition_line_items.count(), 2)

    def test_other_lines_get_new_raise_when_existing_is_locked(self):
        """When the existing raise already has a PO, the remaining lines get a new raise."""
        req = self._make_requisition("UTC-REQ-APP-008", lines=2)
        line1, line2 = list(req.line_items.order_by("line_no"))
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": False, "line_item_ids": [str(line1.id)]})
        RequisitionRaisedForPO.objects.filter(requisition_no=req).update(status="PO_CREATED")

        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": False, "line_item_ids": [str(line2.id)]})
        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req).count(), 2)
        self.assertEqual(
            RequisitionRaisedForPO.objects.filter(requisition_no=req, status="PENDING").count(), 1)

    def test_raise_non_approved_requisition_blocked(self):
        """Requisitions that are not APPROVED cannot be raised for PO."""
        req = self._make_requisition("UTC-REQ-APP-004", status="DRAFT")
        utils = self._make_utils()

        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        self.assertIn("APPROVED", str(ctx.exception))

    def test_different_requisitions_raised_independently(self):
        """Two different approved requisitions can both be raised without conflict."""
        req1 = self._make_requisition("UTC-REQ-APP-005")
        req2 = self._make_requisition("UTC-REQ-APP-006")
        utils = self._make_utils()

        utils.raise_for_po({"requisition_id": str(req1.id), "raise_entire": True})
        utils.raise_for_po({"requisition_id": str(req2.id), "raise_entire": True})

        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req1).count(), 1)
        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req2).count(), 1)


# ─────────────────────────────────────────────────────────────────────────────
# 2. Cancelled record allows a fresh raise
# ─────────────────────────────────────────────────────────────────────────────

class TestRaiseAfterCancel(RaisedForPOBase):
    """A CANCELLED record does not block re-raising the same lines."""

    def test_raise_after_cancel_allowed(self):
        req = self._make_requisition("UTC-REQ-CANCEL-001")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        RequisitionRaisedForPO.objects.filter(requisition_no=req).update(status="CANCELLED")

        result = utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        self.assertIsNotNone(result)

        all_records = RequisitionRaisedForPO.objects.filter(requisition_no=req)
        self.assertEqual(all_records.count(), 2)
        self.assertEqual(all_records.filter(status="CANCELLED").count(), 1)
        self.assertEqual(all_records.filter(status="PENDING").count(), 1)

    def test_second_raise_blocked_when_rfq_status(self):
        """A raise record in RFQ status is active — re-raising its lines is blocked."""
        req = self._make_requisition("UTC-REQ-CANCEL-002")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        RequisitionRaisedForPO.objects.filter(requisition_no=req).update(status="RFQ")

        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        self.assertIn("On RFQ", str(ctx.exception), "Error must reflect the RFQ status label")

    def test_second_raise_blocked_when_po_created(self):
        req = self._make_requisition("UTC-REQ-CANCEL-003")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        RequisitionRaisedForPO.objects.filter(requisition_no=req).update(status="PO_CREATED")

        with self.assertRaises(ValidationError):
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})


# ─────────────────────────────────────────────────────────────────────────────
# 3. Model: no requisition-level constraint (line-level rule lives in the service)
# ─────────────────────────────────────────────────────────────────────────────

class TestNoRequisitionLevelConstraint(RaisedForPOBase):

    def test_requisition_level_constraint_removed(self):
        """Migration 0019 removed it so a requisition can be raised a few lines at a time."""
        names = [c.name for c in RequisitionRaisedForPO._meta.constraints]
        self.assertNotIn("unique_active_raise_per_requisition", names)

    def test_db_allows_two_active_raises_for_one_requisition(self):
        req = self._make_requisition("UTC-REQ-DB-001")
        RequisitionRaisedForPO.objects.create(requisition_no=req, status="PO_CREATED", created_by=self.employee)
        try:
            RequisitionRaisedForPO.objects.create(requisition_no=req, status="PENDING", created_by=self.employee)
        except IntegrityError:
            self.fail("Two active raises for different lines of one requisition must be allowed")


# ─────────────────────────────────────────────────────────────────────────────
# 4. API view returns proper 400 with readable message
# ─────────────────────────────────────────────────────────────────────────────

class TestRaiseForPOAPIResponse(RaisedForPOBase):
    """POST /api/procurement/purchase-order/raised-for-po/raise-for-po/ → 400, never 500, on duplicates."""

    URL = "/api/procurement/purchase-order/raised-for-po/raise-for-po/"

    def setUp(self):
        super().setUp()
        permission = patch(
            "permission_manager.client.HRMPermissionClient.check_user_permission", return_value=True)
        permission.start()
        self.addCleanup(permission.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer test-token-utc")

    def _raise(self, req):
        return self.client.post(
            self.URL, data={"requisition_id": str(req.id), "raise_entire": True}, format="json")

    def test_api_first_raise_returns_201(self):
        response = self._raise(self._make_requisition("UTC-REQ-API-001"))
        self.assertEqual(response.status_code, 201, response.json())

    def test_api_duplicate_raise_returns_400(self):
        req = self._make_requisition("UTC-REQ-API-002")
        self._raise(req)
        response = self._raise(req)

        self.assertEqual(response.status_code, 400, response.json())
        error_msg = response.json()["error"]
        self.assertIn("UTC-REQ-API-002", error_msg)
        self.assertIn("already", error_msg.lower())

    def test_api_returns_400_not_500_on_duplicate(self):
        req = self._make_requisition("UTC-REQ-API-003")
        self._raise(req)
        response = self._raise(req)
        self.assertEqual(response.status_code, 400)

    def test_api_unauthenticated_returns_401(self):
        req = self._make_requisition("UTC-REQ-API-004")
        response = APIClient().post(
            self.URL, data={"requisition_id": str(req.id), "raise_entire": True}, format="json")
        self.assertIn(response.status_code, [401, 403])

    def test_api_permission_denied_returns_403(self):
        """Without the raised-requisitions-for-purchase.create permission the raise is refused."""
        req = self._make_requisition("UTC-REQ-API-006")
        with patch("permission_manager.client.HRMPermissionClient.check_user_permission", return_value=False):
            response = self._raise(req)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(RequisitionRaisedForPO.objects.filter(requisition_no=req).exists())

    def test_api_fetch_returns_200(self):
        req = self._make_requisition("UTC-REQ-API-005")
        self._raise(req)
        response = self.client.get(
            "/api/procurement/purchase-order/raised-for-po/fetch/", {"company_id": str(self.company.pk)})
        self.assertEqual(response.status_code, 200, response.json())
        # Rows are also scoped to the caller's project locations; this fixture's project has
        # none, so only the envelope is asserted here.
        self.assertIn("results", response.json())

    def test_api_fetch_without_company_is_400_not_500(self):
        response = self.client.get("/api/procurement/purchase-order/raised-for-po/fetch/")
        self.assertEqual(response.status_code, 400)
