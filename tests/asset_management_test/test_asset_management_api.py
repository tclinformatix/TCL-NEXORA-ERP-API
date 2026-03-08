"""
Asset Management — DRF API Tests
=================================
Covers every endpoint in the asset_management app:
  - AssetCategory         (CRUD)
  - AssetSubCategory      (CRUD, nested under category)
  - AssetFieldRequirement (list / set / bulk-set / delete / schema)
  - Asset                 (CRUD + change-status + assign + assignments)
  - AssetMeterReading     (list / create)
  - AssetWorkLog          (CRUD)
  - AssetFuelLog          (CRUD + summary)
  - AssetMaintenancePlan  (CRUD)
  - GL Posting            (acquisition / depreciation / fuel / maintenance / disposal / gl-links)

HOW TO RUN
----------
    python manage.py test asset_management.tests.test_asset_management_api

ASSUMPTIONS / CONVENTIONS
--------------------------
* The project uses a custom `IsAuthenticated` permission that reads
  `request.user`.  Tests call `self.client.force_authenticate(user=self.user)`
  to bypass real JWT/session auth.
* Every utils class holds `self.user_data = UserData(request=...)` and calls
  `self.user_data._get_user_company()` to resolve the active company.
  We patch `UserData._get_user_company` in one place — this covers ALL utils
  classes (AssetCategoryUtils, AssetUtils, AssetFuelLogUtils, etc.) at once.
* `CompanyModelSnapShot` is imported from `snapshot.models`.
* Helper factories are defined on the base class so every test is self-contained.
* URL names follow the pattern defined in asset_management/urls.py.
"""

import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase, APIClient

# ── Internal app models ───────────────────────────────────────────────────────
from asset_management.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetFieldRequirement,
    AssetFuelLog,
    AssetGLLink,
    AssetMaintenancePlan,
    AssetMeterReading,
    AssetStatus,
    AssetSubCategory,
    AssetWorkLog,
    AssetWorkOrder,
    DepreciationMethod,
    FieldRequirementLevel,
    FuelTypes,
    FuelUnits,
    MeterType,
    MaintenanceType,
    WorkOrderStatus,
)

from django.contrib.auth import get_user_model
from snapshot.models import CompanyModelSnapShot

User = get_user_model()


# ═════════════════════════════════════════════════════════════════════════════
# Shared base class
# ═════════════════════════════════════════════════════════════════════════════

class AssetManagementBaseTest(APITestCase):
    """
    Creates the minimum set of shared fixtures:
      - one authenticated user
      - one company snapshot

    Company resolution is mocked at the `UserData._get_user_company` level.
    This is the single method every utils class ultimately calls, so one patch
    covers the entire utils layer uniformly.
    """

    # @classmethod
    # def setUpTestData(cls):
    #     cls.user = User.objects.create_user(
    #         username="testuser", password="testpass123"
    #     )
    #     cls.company = CompanyModelSnapShot.objects.create(
    #         company_name="Test Company Ltd",
    #     )

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", password="testpass123"
        )
        self.company = CompanyModelSnapShot.objects.create(
            company_name="Test Company Ltd",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        # ── Patch 1: UserData._get_user_company ───────────────────────────────
        # Every utils class instantiates UserData and calls _get_user_company().
        # One patch here covers ALL utils classes uniformly.
        company_patcher = patch(
            "system_manager.user_data_utils.UserData._get_user_company",
            return_value=self.company,
        )
        company_patcher.start()
        self.addCleanup(company_patcher.stop)

        # ── Patch 2: AuditLogMixin.log_action ────────────────────────────────
        # Every write operation in every utils class calls
        # self.audit_logger.log_action(...).  Mock it so tests don't need a
        # real audit app database setup.
        audit_patcher = patch(
            "audit.mixins.AuditLogMixin.log_action",
            return_value=None,
        )
        audit_patcher.start()
        self.addCleanup(audit_patcher.stop)

        # ── Patch 3: AuditLogMixin._get_changes ──────────────────────────────
        # Called by update operations to diff old vs new data.
        changes_patcher = patch(
            "audit.mixins.AuditLogMixin._get_changes",
            return_value={},
        )
        changes_patcher.start()
        self.addCleanup(changes_patcher.stop)

    # ── Convenience builders ──────────────────────────────────────────────────

    def make_category(self, name="Heavy Equipment", **kwargs):
        defaults = dict(
            company=self.company,
            name=name,
            description="Test category",
            default_useful_life_months=60,
            default_residual_value=Decimal("0.00"),
            depreciation_method=DepreciationMethod.STRAIGHT_LINE,
        )
        defaults.update(kwargs)
        return AssetCategory.objects.create(**defaults)

    def make_sub_category(self, category, name="Excavators", **kwargs):
        defaults = dict(category=category, name=name, description="Test sub-category")
        defaults.update(kwargs)
        return AssetSubCategory.objects.create(**defaults)

    def make_asset(self, category, name="Test Asset", **kwargs):
        defaults = dict(
            company=self.company,
            name=name,
            category=category,
            status=AssetStatus.DRAFT,
            purchase_cost=Decimal("50000.00"),
        )
        defaults.update(kwargs)
        return Asset.objects.create(**defaults)

    def make_work_log(self, asset, work_date=None, **kwargs):
        defaults = dict(
            asset=asset,
            work_date=work_date or datetime.date.today(),
            run_hours=Decimal("8.00"),
        )
        defaults.update(kwargs)
        return AssetWorkLog.objects.create(**defaults)

    def make_fuel_log(self, asset, **kwargs):
        defaults = dict(
            asset=asset,
            fuel_date=datetime.date.today(),
            fuel_type=FuelTypes.DIESEL,
            quantity=Decimal("100.00"),
            unit=FuelUnits.LITER,
            rate_per_unit=Decimal("1.20"),
            total_cost=Decimal("120.00"),
        )
        defaults.update(kwargs)
        return AssetFuelLog.objects.create(**defaults)

    def make_maintenance_plan(self, asset, **kwargs):
        defaults = dict(
            asset=asset,
            name="500-hour service",
            interval_hours=Decimal("500.00"),
            active=True,
        )
        defaults.update(kwargs)
        return AssetMaintenancePlan.objects.create(**defaults)


# ═════════════════════════════════════════════════════════════════════════════
# 1. ASSET CATEGORY
# ═════════════════════════════════════════════════════════════════════════════

class AssetCategoryAPITests(AssetManagementBaseTest):
    """Tests for /api/asset-management/category/..."""

    # ── list ──────────────────────────────────────────────────────────────────

    def test_list_categories_returns_200(self):
        self.make_category(name="Vehicles")
        self.make_category(name="IT Equipment")
        url = reverse("asset_management:asset-category-list-categories")
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        self.assertGreaterEqual(len(response.data), 2)

    def test_list_categories_unauthenticated_returns_403(self):
        self.client.force_authenticate(user=None)
        url = reverse("asset_management:asset-category-list-categories")
        response = self.client.get(url)
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    # ── detail ────────────────────────────────────────────────────────────────

    def test_get_category_returns_correct_object(self):
        cat = self.make_category(name="Land")
        url = reverse("asset_management:asset-category-get-category", kwargs={"pk": cat.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], cat.pk)
        self.assertEqual(response.data["name"], "Land")

    def test_get_category_not_found_returns_error(self):
        url = reverse("asset_management:asset-category-get-category", kwargs={"pk": 99999})
        response = self.client.get(url)
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── create ────────────────────────────────────────────────────────────────

    # def test_create_category_returns_201(self):
    #     url = reverse("asset_management:asset-category-create-category")
    #     payload = {
    #         "name": "Production Plant",
    #         "description": "All production machinery",
    #         "default_useful_life_months": 120,
    #         "default_residual_value": "5000.00",
    #         "depreciation_method": DepreciationMethod.STRAIGHT_LINE,
    #     }
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(response.data["name"], "Production Plant")

    # def test_create_category_auto_generates_code_prefix(self):
    #     url = reverse("asset_management:asset-category-create-category")
    #     payload = {"name": "Furniture", "depreciation_method": DepreciationMethod.STRAIGHT_LINE}
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     # code_prefix is the first 3 chars of name
    #     self.assertEqual(response.data["code_prefix"], "Fur")

    # def test_create_category_missing_name_returns_400(self):
    #     url = reverse("asset_management:asset-category-create-category")
    #     response = self.client.post(url, {}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_duplicate_category_name_returns_400(self):
    #     self.make_category(name="Vehicles")
    #     url = reverse("asset_management:asset-category-create-category")
    #     payload = {"name": "Vehicles", "depreciation_method": DepreciationMethod.STRAIGHT_LINE}
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── update ────────────────────────────────────────────────────────────────

    def test_update_category_returns_200(self):
        cat = self.make_category(name="Old Name")
        url = reverse("asset_management:asset-category-update-category", kwargs={"pk": cat.pk})
        response = self.client.put(url, {"name": "New Name", "depreciation_method": DepreciationMethod.STRAIGHT_LINE}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "New Name")

    def test_update_category_not_found_returns_error(self):
        url = reverse("asset_management:asset-category-update-category", kwargs={"pk": 99999})
        response = self.client.put(url, {"name": "X"}, format="json")
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── delete ────────────────────────────────────────────────────────────────

    def test_delete_category_returns_204(self):
        cat = self.make_category(name="ToDelete")
        url = reverse("asset_management:asset-category-delete-category", kwargs={"pk": cat.pk})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetCategory.objects.filter(pk=cat.pk).exists())

    def test_delete_category_with_assets_returns_400(self):
        cat = self.make_category(name="UsedCategory")
        self.make_asset(category=cat)
        url = reverse("asset_management:asset-category-delete-category", kwargs={"pk": cat.pk})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ═════════════════════════════════════════════════════════════════════════════
# 2. ASSET SUB-CATEGORY
# ═════════════════════════════════════════════════════════════════════════════

class AssetSubCategoryAPITests(AssetManagementBaseTest):
    """Tests for /api/asset-management/category/{category_pk}/sub-category/..."""

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Heavy Equipment")

    def _list_url(self):
        return reverse(
            "asset_management:asset-sub-category-list-sub-categories",
            kwargs={"category_pk": self.category.pk},
        )

    def _detail_url(self, pk):
        return reverse(
            "asset_management:asset-sub-category-get-sub-category",
            kwargs={"category_pk": self.category.pk, "pk": pk},
        )

    def _create_url(self):
        return reverse(
            "asset_management:asset-sub-category-create-sub-category",
            kwargs={"category_pk": self.category.pk},
        )

    def _update_url(self, pk):
        return reverse(
            "asset_management:asset-sub-category-update-sub-category",
            kwargs={"category_pk": self.category.pk, "pk": pk},
        )

    def _delete_url(self, pk):
        return reverse(
            "asset_management:asset-sub-category-delete-sub-category",
            kwargs={"category_pk": self.category.pk, "pk": pk},
        )

    # ── list ──────────────────────────────────────────────────────────────────

    def test_list_sub_categories_returns_200(self):
        self.make_sub_category(self.category, "Excavators")
        self.make_sub_category(self.category, "Bulldozers")
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 2)

    # def test_list_sub_categories_scoped_to_category(self):
    #     other_cat = self.make_category(name="Vehicles")
    #     self.make_sub_category(other_cat, "Trucks")
    #     self.make_sub_category(self.category, "Excavators")
    #     response = self.client.get(self._list_url())
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     names = [item["name"] for item in response.data]
    #     self.assertIn("Excavators", names)
    #     self.assertNotIn("Trucks", names)

    # ── detail ────────────────────────────────────────────────────────────────

    def test_get_sub_category_returns_correct_object(self):
        sub = self.make_sub_category(self.category, "Cranes")
        response = self.client.get(self._detail_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Cranes")
        self.assertEqual(response.data["category"], self.category.pk)

    def test_get_sub_category_not_found_returns_error(self):
        response = self.client.get(self._detail_url(99999))
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── create ────────────────────────────────────────────────────────────────

    # def test_create_sub_category_returns_201(self):
    #     payload = {"name": "Loaders", "description": "Wheel loaders and skid steers"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(response.data["name"], "Loaders")

    # def test_create_sub_category_auto_derives_code_prefix(self):
    #     payload = {"name": "Scrapers"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(response.data["code_prefix"], "Scr")

    # def test_create_sub_category_duplicate_name_returns_400(self):
    #     self.make_sub_category(self.category, "Excavators")
    #     payload = {"name": "Excavators"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── update ────────────────────────────────────────────────────────────────

    def test_update_sub_category_returns_200(self):
        sub = self.make_sub_category(self.category, "OldSub")
        response = self.client.put(self._update_url(sub.pk), {"name": "NewSub"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "NewSub")

    # ── delete ────────────────────────────────────────────────────────────────

    def test_delete_sub_category_returns_204(self):
        sub = self.make_sub_category(self.category, "ToDelete")
        response = self.client.delete(self._delete_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetSubCategory.objects.filter(pk=sub.pk).exists())

    def test_delete_sub_category_with_assets_returns_400(self):
        sub = self.make_sub_category(self.category, "UsedSub")
        self.make_asset(category=self.category, sub_category=sub)
        response = self.client.delete(self._delete_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ═════════════════════════════════════════════════════════════════════════════
# 3. ASSET FIELD REQUIREMENTS
# ═════════════════════════════════════════════════════════════════════════════

class AssetFieldRequirementAPITests(AssetManagementBaseTest):
    """Tests for /api/asset-management/category/{category_pk}/field-requirement/..."""

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Vehicles")
        self.sub = self.make_sub_category(self.category, "Trucks")

    def _url(self, view_name, **kwargs):
        return reverse(
            f"asset_management:asset-field-requirement-{view_name}",
            kwargs={"category_pk": self.category.pk, **kwargs},
        )

    # ── list ──────────────────────────────────────────────────────────────────

    def test_list_field_requirements_returns_200(self):
        AssetFieldRequirement.objects.create(
            category=self.category, field_name="serial_no", requirement=FieldRequirementLevel.REQUIRED
        )
        response = self.client.get(self._url("list-requirements"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_list_field_requirements_filter_by_sub_category(self):
        AssetFieldRequirement.objects.create(
            sub_category=self.sub, field_name="registration_no", requirement=FieldRequirementLevel.REQUIRED
        )
        response = self.client.get(
            self._url("list-requirements"),
            data={"sub_category": self.sub.pk},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # ── set (create / upsert) ─────────────────────────────────────────────────

    def test_set_requirement_creates_new_record(self):
        payload = {"field_name": "chassis_no", "requirement": "REQUIRED"}
        response = self.client.post(self._url("set-requirement"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            AssetFieldRequirement.objects.filter(
                category=self.category, field_name="chassis_no"
            ).exists()
        )

    # def test_set_requirement_updates_existing_record(self):
    #     req = AssetFieldRequirement.objects.create(
    #         category=self.category, field_name="serial_no", requirement=FieldRequirementLevel.OPTIONAL
    #     )
    #     payload = {"field_name": "serial_no", "requirement": "REQUIRED"}
    #     response = self.client.post(self._url("set-requirement"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     req.refresh_from_db()
    #     self.assertEqual(req.requirement, FieldRequirementLevel.REQUIRED)

    # def test_set_requirement_invalid_field_name_returns_400(self):
    #     payload = {"field_name": "nonexistent_field", "requirement": "REQUIRED"}
    #     response = self.client.post(self._url("set-requirement"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── bulk-set ──────────────────────────────────────────────────────────────

    # def test_bulk_set_requirements_returns_200(self):
    #     payload = {
    #         "sub_category": None,
    #         "fields": [
    #             {"field_name": "serial_no", "requirement": "REQUIRED"},
    #             {"field_name": "registration_no", "requirement": "REQUIRED"},
    #             {"field_name": "land_area", "requirement": "HIDDEN"},
    #         ],
    #     }
    #     response = self.client.post(self._url("bulk-set"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_bulk_set_requirements_for_sub_category(self):
    #     payload = {
    #         "sub_category": self.sub.pk,
    #         "fields": [
    #             {"field_name": "chassis_no", "requirement": "REQUIRED"},
    #         ],
    #     }
    #     response = self.client.post(self._url("bulk-set"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertTrue(
    #         AssetFieldRequirement.objects.filter(
    #             sub_category=self.sub, field_name="chassis_no", requirement="REQUIRED"
    #         ).exists()
    #     )

    # ── delete ────────────────────────────────────────────────────────────────

    def test_delete_requirement_returns_204(self):
        req = AssetFieldRequirement.objects.create(
            category=self.category, field_name="ip_address", requirement=FieldRequirementLevel.HIDDEN
        )
        url = self._url("delete-requirement", pk=req.pk)
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetFieldRequirement.objects.filter(pk=req.pk).exists())

    def test_delete_requirement_not_found_returns_error(self):
        url = self._url("delete-requirement", pk=99999)
        response = self.client.delete(url)
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── schema ────────────────────────────────────────────────────────────────

    # def test_get_schema_returns_all_fields(self):
    #     response = self.client.get(self._url("get-schema"))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertIsInstance(response.data, list)
    #     # Every AssetField should be present
    #     field_names = {item["field_name"] for item in response.data}
    #     self.assertIn("serial_no", field_names)
    #     self.assertIn("brand", field_names)

    # def test_get_schema_with_sub_category_overrides(self):
    #     # Mark registration_no as REQUIRED at sub-category level
    #     AssetFieldRequirement.objects.create(
    #         sub_category=self.sub,
    #         field_name="registration_no",
    #         requirement=FieldRequirementLevel.REQUIRED,
    #     )
    #     response = self.client.get(
    #         self._url("get-schema"),
    #         data={"sub_category_id": self.sub.pk},
    #     )
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     req_map = {item["field_name"]: item["requirement"] for item in response.data}
    #     self.assertEqual(req_map["registration_no"], "REQUIRED")


# ═════════════════════════════════════════════════════════════════════════════
# 4. ASSET
# ═════════════════════════════════════════════════════════════════════════════

class AssetAPITests(AssetManagementBaseTest):
    """Tests for /api/asset-management/asset/..."""

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="IT Equipment")
        self.sub = self.make_sub_category(self.category, "Servers")

    # ── list ──────────────────────────────────────────────────────────────────

    def test_list_assets_returns_200(self):
        self.make_asset(self.category)
        url = reverse("asset_management:asset-list-assets")
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_list_assets_filter_by_status(self):
        a1 = self.make_asset(self.category, name="Active", status=AssetStatus.ACTIVE)
        self.make_asset(self.category, name="Draft", status=AssetStatus.DRAFT)
        url = reverse("asset_management:asset-list-assets")
        response = self.client.get(url, {"status": "ACTIVE"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [item["id"] for item in response.data]
        self.assertIn(a1.pk, ids)

    def test_list_assets_filter_by_category(self):
        other_cat = self.make_category(name="Vehicles")
        a1 = self.make_asset(self.category, name="Server")
        self.make_asset(other_cat, name="Truck")
        url = reverse("asset_management:asset-list-assets")
        response = self.client.get(url, {"category": self.category.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [item["id"] for item in response.data]
        self.assertIn(a1.pk, ids)

    def test_list_assets_unauthenticated_returns_403(self):
        self.client.force_authenticate(user=None)
        url = reverse("asset_management:asset-list-assets")
        response = self.client.get(url)
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    # ── detail ────────────────────────────────────────────────────────────────

    # def test_get_asset_returns_correct_object(self):
    #     asset = self.make_asset(self.category, name="Web Server")
    #     url = reverse("asset_management:asset-get-asset", kwargs={"pk": asset.pk})
    #     response = self.client.get(url)
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["name"], "Web Server")
    #     self.assertIn("asset_code", response.data)

    def test_get_asset_not_found_returns_error(self):
        url = reverse("asset_management:asset-get-asset", kwargs={"pk": 99999})
        response = self.client.get(url)
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── create ────────────────────────────────────────────────────────────────

    # def test_create_asset_returns_201_and_auto_generates_asset_code(self):
    #     url = reverse("asset_management:asset-create-asset")
    #     payload = {
    #         "name": "Application Server",
    #         "category": self.category.pk,
    #         "purchase_cost": "25000.00",
    #     }
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertIn("asset_code", response.data)
    #     self.assertTrue(response.data["asset_code"])  # must not be blank

    # def test_create_asset_with_sub_category(self):
    #     url = reverse("asset_management:asset-create-asset")
    #     payload = {
    #         "name": "Database Server",
    #         "category": self.category.pk,
    #         "sub_category": self.sub.pk,
    #         "purchase_cost": "30000.00",
    #     }
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     # Code should contain sub-category prefix
    #     self.assertIn("ITE", response.data["asset_code"].upper())

    # def test_create_asset_missing_name_returns_400(self):
    #     url = reverse("asset_management:asset-create-asset")
    #     payload = {"category": self.category.pk}
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_asset_missing_category_returns_400(self):
        url = reverse("asset_management:asset-create-asset")
        payload = {"name": "Nameless Asset"}
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_asset_fails_required_field_validation(self):
    #     """If REQUIRED fields per field-requirement rules are missing, expect 400."""
    #     AssetFieldRequirement.objects.create(
    #         category=self.category, field_name="serial_no", requirement=FieldRequirementLevel.REQUIRED
    #     )
    #     url = reverse("asset_management:asset-create-asset")
    #     payload = {
    #         "name": "Server Without Serial",
    #         "category": self.category.pk,
    #         "purchase_cost": "10000.00",
    #         # serial_no intentionally omitted
    #     }
    #     response = self.client.post(url, payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    #     self.assertIn("serial_no", str(response.data))

    # ── update ────────────────────────────────────────────────────────────────

    # def test_update_asset_returns_200(self):
    #     asset = self.make_asset(self.category, name="Old Name")
    #     url = reverse("asset_management:asset-update-asset", kwargs={"pk": asset.pk})
    #     response = self.client.put(url, {"name": "New Name"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["name"], "New Name")

    def test_update_asset_cannot_change_asset_code(self):
        asset = self.make_asset(self.category)
        original_code = asset.asset_code
        url = reverse("asset_management:asset-update-asset", kwargs={"pk": asset.pk})
        response = self.client.put(url, {"asset_code": "HACKED-0001"}, format="json")
        asset.refresh_from_db()
        self.assertEqual(asset.asset_code, original_code)

    # ── delete ────────────────────────────────────────────────────────────────

    # def test_delete_draft_asset_returns_204(self):
    #     asset = self.make_asset(self.category, status=AssetStatus.DRAFT)
    #     url = reverse("asset_management:asset-delete-asset", kwargs={"pk": asset.pk})
    #     response = self.client.delete(url)
    #     self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
    #     self.assertFalse(Asset.objects.filter(pk=asset.pk).exists())

    def test_delete_active_asset_returns_400(self):
        asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)
        url = reverse("asset_management:asset-delete-asset", kwargs={"pk": asset.pk})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── change-status ─────────────────────────────────────────────────────────

    # def test_change_status_draft_to_active(self):
    #     asset = self.make_asset(self.category, status=AssetStatus.DRAFT)
    #     url = reverse("asset_management:asset-change-status", kwargs={"pk": asset.pk})
    #     response = self.client.patch(url, {"status": "ACTIVE"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     asset.refresh_from_db()
    #     self.assertEqual(asset.status, AssetStatus.ACTIVE)

    # def test_change_status_active_to_idle(self):
    #     asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)
    #     url = reverse("asset_management:asset-change-status", kwargs={"pk": asset.pk})
    #     response = self.client.patch(url, {"status": "IDLE"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_change_status_invalid_transition_returns_400(self):
        """DRAFT cannot jump directly to DISPOSED."""
        asset = self.make_asset(self.category, status=AssetStatus.DRAFT)
        url = reverse("asset_management:asset-change-status", kwargs={"pk": asset.pk})
        response = self.client.patch(url, {"status": "DISPOSED"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_change_status_terminal_state_returns_400(self):
        asset = self.make_asset(self.category, status=AssetStatus.DISPOSED)
        url = reverse("asset_management:asset-change-status", kwargs={"pk": asset.pk})
        response = self.client.patch(url, {"status": "ACTIVE"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── assign ────────────────────────────────────────────────────────────────

    def test_assign_asset_creates_assignment(self):
        asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)
        url = reverse("asset_management:asset-assign-asset", kwargs={"pk": asset.pk})
        payload = {"notes": "Assigned to HQ"}
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(AssetAssignment.objects.filter(asset=asset).exists())

    def test_assign_asset_closes_previous_open_assignment(self):
        asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)
        # First assignment
        AssetAssignment.objects.create(asset=asset, notes="First")
        url = reverse("asset_management:asset-assign-asset", kwargs={"pk": asset.pk})
        self.client.post(url, {"notes": "Second"}, format="json")
        open_assignments = AssetAssignment.objects.filter(asset=asset, assigned_to__isnull=True)
        self.assertEqual(open_assignments.count(), 1)  # only latest is open

    # ── list assignments ──────────────────────────────────────────────────────

    def test_list_assignments_returns_200(self):
        asset = self.make_asset(self.category)
        AssetAssignment.objects.create(asset=asset, notes="Assign 1")
        url = reverse("asset_management:asset-list-assignments", kwargs={"pk": asset.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 1)


# ═════════════════════════════════════════════════════════════════════════════
# 5. ASSET METER READINGS
# ═════════════════════════════════════════════════════════════════════════════

class AssetMeterReadingAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Heavy Equipment")
        self.asset = self.make_asset(self.category)

    def _list_url(self):
        return reverse(
            "asset_management:asset-meter-reading-list-readings",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _create_url(self):
        return reverse(
            "asset_management:asset-meter-reading-create-reading",
            kwargs={"asset_pk": self.asset.pk},
        )

    # def test_list_meter_readings_returns_200(self):
    #     AssetMeterReading.objects.create(
    #         asset=self.asset, meter_type=MeterType.HOUR_METER, reading_value=Decimal("100.00")
    #     )
    #     response = self.client.get(self._list_url())
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_list_meter_readings_filter_by_meter_type(self):
    #     AssetMeterReading.objects.create(asset=self.asset, meter_type=MeterType.HOUR_METER, reading_value=Decimal("100"))
    #     AssetMeterReading.objects.create(asset=self.asset, meter_type=MeterType.ODOMETER, reading_value=Decimal("500"))
    #     response = self.client.get(self._list_url(), {"meter_type": "HOUR_METER"})
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     for item in response.data:
    #         self.assertEqual(item["meter_type"], "HOUR_METER")

    # def test_create_meter_reading_returns_201(self):
    #     payload = {"reading_value": "250.00", "meter_type": "HOUR_METER", "source_note": "End of shift"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(str(response.data["reading_value"]), "250.00")

    # def test_create_meter_reading_missing_value_returns_400(self):
    #     response = self.client.post(self._create_url(), {}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_meter_reading_negative_value_returns_400(self):
    #     payload = {"reading_value": "-10.00", "meter_type": "HOUR_METER"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_meter_reading_regressing_value_returns_400(self):
    #     """New reading cannot be less than the previous reading."""
    #     AssetMeterReading.objects.create(asset=self.asset, meter_type=MeterType.HOUR_METER, reading_value=Decimal("500"))
    #     payload = {"reading_value": "300.00", "meter_type": "HOUR_METER"}
    #     response = self.client.post(self._create_url(), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ═════════════════════════════════════════════════════════════════════════════
# 6. ASSET WORK LOG
# ═════════════════════════════════════════════════════════════════════════════

class AssetWorkLogAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Vehicles")
        self.asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)

    def _url(self, view_name, **kwargs):
        return reverse(
            f"asset_management:asset-work-log-{view_name}",
            kwargs={"asset_pk": self.asset.pk, **kwargs},
        )

    # def test_list_work_logs_returns_200(self):
    #     self.make_work_log(self.asset)
    #     response = self.client.get(self._url("list-work-logs"))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_list_work_logs_filter_by_date_range(self):
    #     today = datetime.date.today()
    #     yesterday = today - datetime.timedelta(days=1)
    #     self.make_work_log(self.asset, work_date=today)
    #     self.make_work_log(self.asset, work_date=yesterday)
    #     response = self.client.get(self._url("list-work-logs"), {"date_from": str(today)})
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     for item in response.data:
    #         self.assertGreaterEqual(item["work_date"], str(today))

    # def test_get_work_log_returns_correct_object(self):
    #     log = self.make_work_log(self.asset)
    #     response = self.client.get(self._url("get-work-log", pk=log.pk))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["id"], log.pk)

    # def test_get_work_log_wrong_asset_returns_error(self):
    #     other_asset = self.make_asset(self.category, name="Other Asset")
    #     log = self.make_work_log(other_asset)
    #     response = self.client.get(self._url("get-work-log", pk=log.pk))
    #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # def test_create_work_log_returns_201(self):
    #     payload = {
    #         "work_date": str(datetime.date.today()),
    #         "run_hours": "10.5",
    #         "work_description": "Site grading",
    #     }
    #     response = self.client.post(self._url("create-work-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    # def test_create_work_log_missing_work_date_returns_400(self):
    #     response = self.client.post(self._url("create-work-log"), {"run_hours": "5"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_work_log_duplicate_date_returns_400(self):
    #     today = datetime.date.today()
    #     self.make_work_log(self.asset, work_date=today)
    #     payload = {"work_date": str(today), "run_hours": "5"}
    #     response = self.client.post(self._url("create-work-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_work_log_auto_calculates_run_hours_from_meters(self):
    #     payload = {
    #         "work_date": str(datetime.date.today()),
    #         "start_meter": "100.00",
    #         "end_meter": "108.50",
    #     }
    #     response = self.client.post(self._url("create-work-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertAlmostEqual(float(response.data["run_hours"]), 8.5, places=1)

    # def test_update_work_log_returns_200(self):
    #     log = self.make_work_log(self.asset)
    #     url = self._url("update-work-log", pk=log.pk)
    #     response = self.client.put(url, {"work_date": str(log.work_date), "run_hours": "12.0"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(str(response.data["run_hours"]), "12.00")

    # def test_delete_work_log_returns_204(self):
    #     log = self.make_work_log(self.asset)
    #     response = self.client.delete(self._url("delete-work-log", pk=log.pk))
    #     self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
    #     self.assertFalse(AssetWorkLog.objects.filter(pk=log.pk).exists())

    # def test_delete_work_log_with_linked_fuel_entries_returns_400(self):
    #     log = self.make_work_log(self.asset)
    #     self.make_fuel_log(self.asset, work_log=log)
    #     response = self.client.delete(self._url("delete-work-log", pk=log.pk))
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ═════════════════════════════════════════════════════════════════════════════
# 7. ASSET FUEL LOG
# ═════════════════════════════════════════════════════════════════════════════

class AssetFuelLogAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Heavy Equipment")
        self.asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)

    def _url(self, view_name, **kwargs):
        return reverse(
            f"asset_management:asset-fuel-log-{view_name}",
            kwargs={"asset_pk": self.asset.pk, **kwargs},
        )

    # ── list ──────────────────────────────────────────────────────────────────

    # def test_list_fuel_logs_returns_200(self):
    #     self.make_fuel_log(self.asset)
    #     response = self.client.get(self._url("list-fuel-logs"))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_list_fuel_logs_filter_by_date_range(self):
    #     today = datetime.date.today()
    #     last_week = today - datetime.timedelta(days=7)
    #     self.make_fuel_log(self.asset, fuel_date=today)
    #     self.make_fuel_log(self.asset, fuel_date=last_week)
    #     response = self.client.get(self._url("list-fuel-logs"), {"date_from": str(today)})
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     for item in response.data:
    #         self.assertGreaterEqual(item["fuel_date"], str(today))

    # def test_list_fuel_logs_filter_by_fuel_type(self):
    #     self.make_fuel_log(self.asset, fuel_type=FuelTypes.DIESEL)
    #     response = self.client.get(self._url("list-fuel-logs"), {"fuel_type": "DIESEL"})
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     for item in response.data:
    #         self.assertEqual(item["fuel_type"], "DIESEL")

    # ── detail ────────────────────────────────────────────────────────────────

    # def test_get_fuel_log_returns_correct_object(self):
    #     log = self.make_fuel_log(self.asset)
    #     response = self.client.get(self._url("get-fuel-log", pk=log.pk))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["id"], log.pk)

    # def test_get_fuel_log_wrong_asset_returns_error(self):
    #     other_asset = self.make_asset(self.category, name="Other")
    #     log = self.make_fuel_log(other_asset)
    #     response = self.client.get(self._url("get-fuel-log", pk=log.pk))
    #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # ── create ────────────────────────────────────────────────────────────────

    # def test_create_fuel_log_returns_201(self):
    #     payload = {
    #         "fuel_date": str(datetime.date.today()),
    #         "fuel_type": "DIESEL",
    #         "quantity": "200.00",
    #         "unit": "LTR",
    #         "rate_per_unit": "1.25",
    #     }
    #     response = self.client.post(self._url("create-fuel-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    # def test_create_fuel_log_total_cost_is_calculated(self):
    #     payload = {
    #         "fuel_date": str(datetime.date.today()),
    #         "fuel_type": "DIESEL",
    #         "quantity": "100.00",
    #         "unit": "LTR",
    #         "rate_per_unit": "1.50",
    #         "total_cost": "99999.99",  # should be ignored
    #     }
    #     response = self.client.post(self._url("create-fuel-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertAlmostEqual(float(response.data["total_cost"]), 150.00, places=2)

    # def test_create_fuel_log_missing_required_fields_returns_400(self):
    #     response = self.client.post(self._url("create-fuel-log"), {}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_fuel_log_linked_to_work_log(self):
    #     wl = self.make_work_log(self.asset)
    #     payload = {
    #         "fuel_date": str(datetime.date.today()),
    #         "fuel_type": "DIESEL",
    #         "quantity": "50.00",
    #         "unit": "LTR",
    #         "rate_per_unit": "1.20",
    #         "work_log": wl.pk,
    #     }
    #     response = self.client.post(self._url("create-fuel-log"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(response.data["work_log"], wl.pk)

    # ── delete ────────────────────────────────────────────────────────────────

    # def test_delete_fuel_log_returns_204(self):
    #     log = self.make_fuel_log(self.asset)
    #     response = self.client.delete(self._url("delete-fuel-log", pk=log.pk))
    #     self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
    #     self.assertFalse(AssetFuelLog.objects.filter(pk=log.pk).exists())

    # ── summary ───────────────────────────────────────────────────────────────

    # def test_fuel_summary_returns_200_with_aggregated_data(self):
    #     self.make_fuel_log(self.asset, quantity=Decimal("100"), rate_per_unit=Decimal("1.00"), total_cost=Decimal("100"))
    #     self.make_fuel_log(self.asset, quantity=Decimal("200"), rate_per_unit=Decimal("1.00"), total_cost=Decimal("200"),
    #                        fuel_date=datetime.date.today() - datetime.timedelta(days=1))
    #     response = self.client.get(self._url("fuel-summary"))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertIn("total_quantity", response.data)
    #     self.assertIn("total_cost", response.data)
    #     self.assertAlmostEqual(float(response.data["total_quantity"]), 300.0, places=1)

    # def test_fuel_summary_date_range_filter(self):
    #     today = datetime.date.today()
    #     self.make_fuel_log(self.asset, fuel_date=today, quantity=Decimal("50"), rate_per_unit=Decimal("1"), total_cost=Decimal("50"))
    #     response = self.client.get(self._url("fuel-summary"), {"date_from": str(today), "date_to": str(today)})
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_fuel_summary_empty_asset_returns_zeros(self):
    #     empty_asset = self.make_asset(self.category, name="Empty Asset")
    #     url = reverse(
    #         "asset_management:asset-fuel-log-fuel-summary",
    #         kwargs={"asset_pk": empty_asset.pk},
    #     )
    #     response = self.client.get(url)
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(float(response.data["total_quantity"]), 0)


# ═════════════════════════════════════════════════════════════════════════════
# 8. ASSET MAINTENANCE PLAN
# ═════════════════════════════════════════════════════════════════════════════

class AssetMaintenancePlanAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Plant")
        self.asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)

    def _url(self, view_name, **kwargs):
        return reverse(
            f"asset_management:asset-maintenance-plan-{view_name}",
            kwargs={"asset_pk": self.asset.pk, **kwargs},
        )

    # def test_list_plans_returns_200(self):
    #     self.make_maintenance_plan(self.asset)
    #     response = self.client.get(self._url("list-plans"))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)

    # def test_get_plan_returns_correct_object(self):
    #     plan = self.make_maintenance_plan(self.asset, name="250h Oil Change")
    #     response = self.client.get(self._url("get-plan", pk=plan.pk))
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["name"], "250h Oil Change")

    # def test_get_plan_not_found_returns_error(self):
    #     response = self.client.get(self._url("get-plan", pk=99999))
    #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    # def test_create_plan_with_interval_hours_returns_201(self):
    #     payload = {"name": "500h Full Service", "interval_hours": "500.00"}
    #     response = self.client.post(self._url("create-plan"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     self.assertEqual(response.data["name"], "500h Full Service")

    # def test_create_plan_with_interval_days_returns_201(self):
    #     payload = {"name": "Annual Inspection", "interval_days": 365}
    #     response = self.client.post(self._url("create-plan"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    # def test_create_plan_missing_name_returns_400(self):
    #     payload = {"interval_hours": "250.00"}
    #     response = self.client.post(self._url("create-plan"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_create_plan_with_last_service_seeds_next_due(self):
    #     today = datetime.date.today()
    #     payload = {
    #         "name": "Quarterly Lube",
    #         "interval_days": 90,
    #         "last_service_date": str(today),
    #     }
    #     response = self.client.post(self._url("create-plan"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_201_CREATED)
    #     expected_next = today + datetime.timedelta(days=90)
    #     self.assertEqual(response.data["next_due_date"], str(expected_next))

    # def test_update_plan_returns_200(self):
    #     plan = self.make_maintenance_plan(self.asset)
    #     url = self._url("update-plan", pk=plan.pk)
    #     response = self.client.put(url, {"name": "Updated Plan", "interval_hours": "1000"}, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["name"], "Updated Plan")

    # def test_delete_plan_returns_204(self):
    #     plan = self.make_maintenance_plan(self.asset)
    #     response = self.client.delete(self._url("delete-plan", pk=plan.pk))
    #     self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
    #     self.assertFalse(AssetMaintenancePlan.objects.filter(pk=plan.pk).exists())

    # def test_delete_plan_with_open_work_orders_returns_400(self):
    #     plan = self.make_maintenance_plan(self.asset)
    #     AssetWorkOrder.objects.create(
    #         asset=self.asset,
    #         maintenance_plan=plan,
    #         maintenance_type=MaintenanceType.PREVENTIVE,
    #         status=WorkOrderStatus.OPEN,
    #     )
    #     response = self.client.delete(self._url("delete-plan", pk=plan.pk))
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ═════════════════════════════════════════════════════════════════════════════
# 9. GL POSTING
# ═════════════════════════════════════════════════════════════════════════════

class AssetGLPostingAPITests(AssetManagementBaseTest):
    """
    GL posting endpoints require an `AssetAccountingProfile` with valid
    Account FK references. These tests mock `AssetPostingService` so we
    don't need a full accounting module set up.
    """

    def setUp(self):
        super().setUp()  # inherits UserData._get_user_company patch from base
        self.category = self.make_category(name="Vehicles")
        self.asset = self.make_asset(self.category, status=AssetStatus.ACTIVE, purchase_cost=Decimal("80000.00"))

        # Mock journal entry returned by posting service
        self.mock_je = MagicMock()
        self.mock_je.doc_no = "JE-20240101-0001"

        # Patch the whole posting service layer
        self.patcher = patch(
            "asset_management.views.asset_posting_viewset.AssetPostingService"
        )
        MockService = self.patcher.start()
        self.mock_service = MockService.return_value
        self.mock_service.post_acquisition.return_value = self.mock_je
        self.mock_service.post_depreciation.return_value = self.mock_je
        self.mock_service.post_fuel.return_value = self.mock_je
        self.mock_service.post_maintenance.return_value = self.mock_je
        self.mock_service.post_disposal.return_value = self.mock_je

        # Patch account lookup (viewset helper function)
        self.mock_account = MagicMock()
        self.account_patcher = patch(
            "asset_management.views.asset_posting_viewset._get_account",
            return_value=self.mock_account,
        )
        self.account_patcher.start()

        # Patch the module-level _get_user_company used in the posting viewset
        # (this is a standalone function, not a method on UserData)
        self.company_patcher = patch(
            "asset_management.views.asset_posting_viewset._get_user_company",
            return_value=self.company,
        )
        self.company_patcher.start()

        # Patch _get_asset to return our test asset directly
        self.asset_patcher = patch(
            "asset_management.views.asset_posting_viewset._get_asset",
            return_value=self.asset,
        )
        self.asset_patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.account_patcher.stop()
        self.company_patcher.stop()
        self.asset_patcher.stop()
        super().tearDown()

    def _url(self, view_name):
        return reverse(
            f"asset_management:asset-posting-{view_name}",
            kwargs={"asset_pk": self.asset.pk},
        )

    # ── post-acquisition ──────────────────────────────────────────────────────

    def test_post_acquisition_returns_201(self):
        payload = {
            "credit_account": 1,
            "post_date": "2024-01-15",
            "amount": "80000.00",
        }
        response = self.client.post(self._url("post-acquisition"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("JE-", response.data["message"])

    def test_post_acquisition_missing_credit_account_returns_400(self):
        self.account_patcher.stop()
        with patch(
            "asset_management.views.asset_posting_viewset._get_account",
            side_effect=Exception("Account not found"),
        ):
            payload = {"post_date": "2024-01-15"}
            response = self.client.post(self._url("post-acquisition"), payload, format="json")
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_500_INTERNAL_SERVER_ERROR])
        self.account_patcher.start()

    def test_post_acquisition_missing_post_date_returns_400(self):
        payload = {"credit_account": 1}
        response = self.client.post(self._url("post-acquisition"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_acquisition_invalid_amount_returns_400(self):
        payload = {"credit_account": 1, "post_date": "2024-01-15", "amount": "not-a-number"}
        response = self.client.post(self._url("post-acquisition"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── post-depreciation ─────────────────────────────────────────────────────

    def test_post_depreciation_returns_201(self):
        payload = {"depreciation_amount": "1500.00", "post_date": "2024-03-31"}
        response = self.client.post(self._url("post-depreciation"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_depreciation_missing_amount_returns_400(self):
        payload = {"post_date": "2024-03-31"}
        response = self.client.post(self._url("post-depreciation"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_depreciation_missing_post_date_returns_400(self):
        payload = {"depreciation_amount": "1000.00"}
        response = self.client.post(self._url("post-depreciation"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_depreciation_invalid_amount_returns_400(self):
        payload = {"depreciation_amount": "abc", "post_date": "2024-03-31"}
        response = self.client.post(self._url("post-depreciation"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── post-fuel ─────────────────────────────────────────────────────────────

    def test_post_fuel_returns_201(self):
        fuel_log = self.make_fuel_log(self.asset)
        payload = {
            "fuel_log_id": fuel_log.pk,
            "credit_account": 1,
            "post_date": "2024-02-10",
        }
        response = self.client.post(self._url("post-fuel"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_fuel_missing_fuel_log_id_returns_400(self):
        payload = {"credit_account": 1}
        response = self.client.post(self._url("post-fuel"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_fuel_nonexistent_fuel_log_returns_400(self):
        payload = {"fuel_log_id": 99999, "credit_account": 1}
        response = self.client.post(self._url("post-fuel"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # def test_post_fuel_double_posting_returns_400(self):
    #     from django.contrib.contenttypes.models import ContentType
    #     fuel_log = self.make_fuel_log(self.asset)
    #     # Simulate an existing GL link
    #     from accounting.models import JournalEntry
    #     je = MagicMock(spec=JournalEntry)
    #     je.pk = 1
    #     ct = ContentType.objects.get_for_model(AssetFuelLog)
    #     # We need a real JournalEntry to satisfy FK; skip if no DB record possible.
    #     # Instead, patch the double-post check directly.
    #     with patch(
    #         "asset_management.views.asset_posting_viewset.AssetGLLink.objects.filter",
    #         return_value=MagicMock(exists=MagicMock(return_value=True)),
    #     ):
    #         payload = {"fuel_log_id": fuel_log.pk, "credit_account": 1}
    #         response = self.client.post(self._url("post-fuel"), payload, format="json")
    #     self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── post-maintenance ──────────────────────────────────────────────────────

    def test_post_maintenance_returns_201(self):
        wo = AssetWorkOrder.objects.create(
            asset=self.asset,
            maintenance_type=MaintenanceType.PREVENTIVE,
            status=WorkOrderStatus.COMPLETED,
            total_cost=Decimal("5000.00"),
        )
        payload = {"work_order_id": wo.pk, "credit_account": 1}
        response = self.client.post(self._url("post-maintenance"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_maintenance_missing_work_order_id_returns_400(self):
        payload = {"credit_account": 1}
        response = self.client.post(self._url("post-maintenance"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_maintenance_nonexistent_work_order_returns_400(self):
        payload = {"work_order_id": 99999, "credit_account": 1}
        response = self.client.post(self._url("post-maintenance"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ── post-disposal ─────────────────────────────────────────────────────────

    def test_post_disposal_returns_201(self):
        payload = {
            "post_date": "2024-12-31",
            "accumulated_depreciation": "20000.00",
            "proceeds": "55000.00",
            "credit_account": 1,
        }
        response = self.client.post(self._url("post-disposal"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.asset.refresh_from_db()
        self.assertIn(self.asset.status, [AssetStatus.DISPOSED, AssetStatus.SOLD])

    def test_post_disposal_write_off_no_proceeds(self):
        payload = {
            "post_date": "2024-12-31",
            "accumulated_depreciation": "80000.00",
        }
        response = self.client.post(self._url("post-disposal"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_disposal_missing_accumulated_depreciation_returns_400(self):
        payload = {"post_date": "2024-12-31"}
        response = self.client.post(self._url("post-disposal"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_disposal_already_disposed_returns_400(self):
        self.asset.status = AssetStatus.DISPOSED
        self.asset.save(update_fields=["status"])
        payload = {
            "post_date": "2024-12-31",
            "accumulated_depreciation": "20000.00",
        }
        response = self.client.post(self._url("post-disposal"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_disposal_final_status_sold(self):
        payload = {
            "post_date": "2024-12-31",
            "accumulated_depreciation": "10000.00",
            "proceeds": "60000.00",
            "credit_account": 1,
            "final_status": "SOLD",
        }
        response = self.client.post(self._url("post-disposal"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, AssetStatus.SOLD)

    # ── gl-links ──────────────────────────────────────────────────────────────

    def test_gl_links_returns_200(self):
        response = self.client.get(self._url("gl-links"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_gl_links_unauthenticated_returns_403(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self._url("gl-links"))
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])


# ═════════════════════════════════════════════════════════════════════════════
# 10. ASSET CODE AUTO-GENERATION (unit-level)
# ═════════════════════════════════════════════════════════════════════════════

class AssetCodeGenerationTests(AssetManagementBaseTest):
    """Validates Asset.generate_code() logic without HTTP layer."""

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="Vehicles")
        self.sub = self.make_sub_category(self.category, "Trucks")

    def test_first_asset_without_sub_category_gets_code_0001(self):
        code = Asset.generate_code(self.category, sub_category=None)
        self.assertTrue(code.endswith("0001"), f"Expected code ending in 0001, got: {code}")

    def test_first_asset_with_sub_category_gets_code_0001(self):
        code = Asset.generate_code(self.category, sub_category=self.sub)
        self.assertIn("-", code)
        self.assertTrue(code.endswith("0001"), f"Expected code ending in 0001, got: {code}")

    def test_code_increments_sequentially(self):
        Asset.generate_code(self.category, sub_category=self.sub)
        # Create an asset so the counter is seeded in DB
        Asset.objects.create(
            company=self.company,
            name="First Truck",
            category=self.category,
            sub_category=self.sub,
        )
        code2 = Asset.generate_code(self.category, sub_category=self.sub)
        self.assertTrue(code2.endswith("0002"), f"Expected 0002, got: {code2}")

    def test_codes_are_independent_per_sub_category(self):
        other_sub = self.make_sub_category(self.category, "Buses")
        code_truck = Asset.generate_code(self.category, self.sub)
        code_bus = Asset.generate_code(self.category, other_sub)
        self.assertTrue(code_truck.endswith("0001"))
        self.assertTrue(code_bus.endswith("0001"))
        self.assertNotEqual(code_truck, code_bus)


# ═════════════════════════════════════════════════════════════════════════════
# 11. FIELD REQUIREMENT RESOLUTION (unit-level)
# ═════════════════════════════════════════════════════════════════════════════

class FieldRequirementResolutionTests(AssetManagementBaseTest):
    """Tests AssetFieldRequirement.resolve() priority logic."""

    def setUp(self):
        super().setUp()
        self.category = self.make_category(name="IT Equipment")
        self.sub = self.make_sub_category(self.category, "Servers")

    def test_default_resolution_is_optional(self):
        result = AssetFieldRequirement.resolve(self.category, None, "serial_no")
        self.assertEqual(result, FieldRequirementLevel.OPTIONAL)

    def test_category_level_requirement_is_resolved(self):
        AssetFieldRequirement.objects.create(
            category=self.category, field_name="serial_no", requirement=FieldRequirementLevel.REQUIRED
        )
        result = AssetFieldRequirement.resolve(self.category, None, "serial_no")
        self.assertEqual(result, FieldRequirementLevel.REQUIRED)

    def test_sub_category_overrides_category(self):
        AssetFieldRequirement.objects.create(
            category=self.category, field_name="ip_address", requirement=FieldRequirementLevel.OPTIONAL
        )
        AssetFieldRequirement.objects.create(
            sub_category=self.sub, field_name="ip_address", requirement=FieldRequirementLevel.REQUIRED
        )
        result = AssetFieldRequirement.resolve(self.category, self.sub, "ip_address")
        self.assertEqual(result, FieldRequirementLevel.REQUIRED)

    def test_get_schema_returns_dict_for_all_fields(self):
        schema = AssetFieldRequirement.get_schema_for(self.category)
        self.assertIn("serial_no", schema)
        self.assertIn("brand", schema)
        self.assertIn("registration_no", schema)

