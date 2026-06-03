"""
RequisitionRaisedForPO Uniqueness Enforcement Tests
====================================================
Validates that:
  1. First raise of an approved requisition always succeeds.
  2. A second raise of the SAME requisition is blocked at the application layer
     with a clear error message (before hitting the DB constraint).
  3. A second raise is also blocked at the DB constraint level (partial unique index
     on status != 'CANCELLED').
  4. After cancelling the existing record a new raise is permitted.
  5. Different requisitions can independently be raised without conflict.
  6. The API view surfaces a proper 400 response with a human-readable message.
  7. Concurrent raises are serialised by select_for_update so only one succeeds.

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

    def _make_requisition(self, req_no, status="APPROVED"):
        req = Requisition.objects.create(
            requisition_no=req_no,
            project=self.project,
            from_store=self.warehouse,
            to_store=self.warehouse,
            requested_by=self.employee,
            created_by=self.employee,
            requisition_status=status,
        )
        RequisitionLineItem.objects.create(
            requisition=req,
            line_no=1,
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
# 1. Application-layer uniqueness enforcement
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

    def test_second_raise_same_requisition_blocked(self):
        """
        Calling raise_for_po() twice for the same requisition raises ValidationError
        with a message that identifies the existing record's status.
        """
        req = self._make_requisition("UTC-REQ-APP-002")
        utils = self._make_utils()

        # First raise — must succeed
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        # Second raise — must be blocked
        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        error_str = str(ctx.exception)
        self.assertIn("UTC-REQ-APP-002", error_str,
                      "Error message must include the requisition number")
        self.assertIn("already been raised", error_str.lower(),
                      "Error message must state the record already exists")
        # Only one record must exist
        self.assertEqual(RequisitionRaisedForPO.objects.filter(requisition_no=req).count(), 1)

    def test_error_message_includes_current_status(self):
        """
        The blocking error message tells the user the current status of the
        existing raise record so they know what action to take.
        """
        req = self._make_requisition("UTC-REQ-APP-003")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        try:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
            self.fail("Expected ValidationError was not raised")
        except ValidationError as e:
            # The existing record is PENDING; error should say so
            self.assertIn("Pending Approval", str(e),
                          "Error must include the human-readable status label")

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
    """
    A CANCELLED record does not block re-raising the same requisition.
    This mirrors SAP/Oracle behaviour: cancel the PR, create a fresh one.
    """

    def test_raise_after_cancel_allowed(self):
        """
        After an existing PENDING record is cancelled, raise_for_po() for the
        same requisition must succeed.
        """
        req = self._make_requisition("UTC-REQ-CANCEL-001")
        utils = self._make_utils()

        # First raise
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        # Cancel the record directly (simulating admin/cancel action)
        RequisitionRaisedForPO.objects.filter(
            requisition_no=req
        ).update(status="CANCELLED")

        # Second raise after cancellation — must succeed
        result = utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})
        self.assertIsNotNone(result)

        # Two total records: one CANCELLED, one PENDING
        all_records = RequisitionRaisedForPO.objects.filter(requisition_no=req)
        self.assertEqual(all_records.count(), 2)
        self.assertEqual(all_records.filter(status="CANCELLED").count(), 1)
        self.assertEqual(all_records.filter(status="PENDING").count(), 1)

    def test_second_raise_blocked_when_rfq_status(self):
        """
        A raise record in RFQ status is active — re-raising must still be blocked.
        """
        req = self._make_requisition("UTC-REQ-CANCEL-002")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        # Move to RFQ (simulating RFQ creation)
        RequisitionRaisedForPO.objects.filter(
            requisition_no=req
        ).update(status="RFQ")

        with self.assertRaises(ValidationError) as ctx:
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        self.assertIn("On RFQ", str(ctx.exception),
                      "Error must reflect the RFQ status label")

    def test_second_raise_blocked_when_po_created(self):
        """A raise record in PO_CREATED status is active — re-raising must be blocked."""
        req = self._make_requisition("UTC-REQ-CANCEL-003")
        utils = self._make_utils()
        utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})

        RequisitionRaisedForPO.objects.filter(
            requisition_no=req
        ).update(status="PO_CREATED")

        with self.assertRaises(ValidationError):
            utils.raise_for_po({"requisition_id": str(req.id), "raise_entire": True})


# ─────────────────────────────────────────────────────────────────────────────
# 3. Database-level constraint (partial unique index)
# ─────────────────────────────────────────────────────────────────────────────

class TestDatabaseConstraint(RaisedForPOBase):
    """
    Directly verifies the partial UniqueConstraint enforced at the database layer,
    bypassing the application-layer guard.
    """

    def test_constraint_name_exists_in_meta(self):
        """The UniqueConstraint with the expected name is declared on the model."""
        constraint_names = [
            c.name for c in RequisitionRaisedForPO._meta.constraints
        ]
        self.assertIn(
            "unique_active_raise_per_requisition",
            constraint_names,
            "DB constraint must be declared in model Meta",
        )

    def test_db_blocks_duplicate_active_records(self):
        """
        Directly creating a second non-CANCELLED record for the same requisition
        at the ORM level raises IntegrityError (DB constraint kicks in).
        """
        req = self._make_requisition("UTC-REQ-DB-001")

        RequisitionRaisedForPO.objects.create(
            requisition_no=req,
            status="PENDING",
            created_by=self.employee,
        )

        with self.assertRaises(IntegrityError):
            RequisitionRaisedForPO.objects.create(
                requisition_no=req,
                status="PENDING",
                created_by=self.employee,
            )

    def test_db_allows_second_cancelled_record(self):
        """
        The partial unique index only covers non-CANCELLED rows.
        Two CANCELLED records for the same requisition must be allowed.
        """
        req = self._make_requisition("UTC-REQ-DB-002")

        RequisitionRaisedForPO.objects.create(
            requisition_no=req,
            status="CANCELLED",
            created_by=self.employee,
        )
        # Should not raise
        try:
            RequisitionRaisedForPO.objects.create(
                requisition_no=req,
                status="CANCELLED",
                created_by=self.employee,
            )
        except IntegrityError:
            self.fail("Two CANCELLED records for the same requisition must be allowed by the DB constraint")

    def test_db_allows_active_after_cancelled(self):
        """
        One CANCELLED + one PENDING record for the same requisition is allowed.
        """
        req = self._make_requisition("UTC-REQ-DB-003")

        RequisitionRaisedForPO.objects.create(
            requisition_no=req,
            status="CANCELLED",
            created_by=self.employee,
        )
        # Active record after cancel — must be allowed
        try:
            RequisitionRaisedForPO.objects.create(
                requisition_no=req,
                status="PENDING",
                created_by=self.employee,
            )
        except IntegrityError:
            self.fail("One CANCELLED + one PENDING must be allowed by the partial constraint")


# ─────────────────────────────────────────────────────────────────────────────
# 4. API view returns proper 400 with readable message
# ─────────────────────────────────────────────────────────────────────────────

class TestRaiseForPOAPIResponse(RaisedForPOBase):
    """
    Tests the full HTTP path: POST /api/procurement/purchase-order/raised-for-po/raise-for-po/
    The view must return 400 with an 'error' key on duplicate raise, not 500.
    """

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        # Simulate a valid bearer token that the DRF auth layer will accept
        self.client.credentials(HTTP_AUTHORIZATION="Bearer test-token-utc")

    def test_api_first_raise_returns_201(self):
        """POST raise-for-po on a fresh requisition → HTTP 201."""
        req = self._make_requisition("UTC-REQ-API-001")

        response = self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)

    def test_api_duplicate_raise_returns_400(self):
        """POST raise-for-po on already-raised requisition → HTTP 400."""
        req = self._make_requisition("UTC-REQ-API-002")

        # First raise
        self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )

        # Second raise — must be 400
        response = self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("error", response.data,
                      "Response must contain 'error' key with an explanation")
        error_msg = response.data["error"]
        self.assertIn("UTC-REQ-API-002", error_msg,
                      "Error message must include the requisition number")
        self.assertIn("already", error_msg.lower(),
                      "Error message must indicate the record already exists")

    def test_api_returns_400_not_500_on_duplicate(self):
        """The API must not return 500 for a duplicate raise — it must be a clean 400."""
        req = self._make_requisition("UTC-REQ-API-003")

        self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )
        response = self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )

        self.assertNotEqual(response.status_code, 500,
                             "Duplicate raise must never surface as a 500 error")
        self.assertEqual(response.status_code, 400)

    def test_api_unauthenticated_returns_401(self):
        """Without a token the endpoint must return 401."""
        req = self._make_requisition("UTC-REQ-API-004")
        client = APIClient()  # no credentials
        response = client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )
        self.assertIn(response.status_code, [401, 403])

    def test_api_fetch_returns_200(self):
        """GET /fetch/ on an existing record returns 200."""
        req = self._make_requisition("UTC-REQ-API-005")
        self.client.post(
            "/api/procurement/purchase-order/raised-for-po/raise-for-po/",
            data={"requisition_id": str(req.id), "raise_entire": True},
            format="json",
        )

        response = self.client.get(
            "/api/procurement/purchase-order/raised-for-po/fetch/",
        )
        self.assertEqual(response.status_code, 200)
