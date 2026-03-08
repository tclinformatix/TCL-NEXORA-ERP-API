"""
Asset Management API Tests
===========================
Tests for all viewsets in the asset_management app.

Mock strategy
-------------
All utils classes call self.user_data._get_user_company() which delegates to
UserData(request)._get_user_company().  We patch that single method at the
UserData class level so every utils instance picks it up automatically.

The posting viewset uses a different company resolution path
(_get_user_company in the viewset module calls AccountingUtils), so it gets
its own patch.

Audit log methods are patched to avoid coupling these tests to the audit app.
"""

import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from asset_management.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetEventType,
    AssetField,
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
    MaintenanceType,
    MeterType,
    WorkOrderStatus,
)


# ---------------------------------------------------------------------------
# Shared base
# ---------------------------------------------------------------------------

class AssetManagementBaseTest(TestCase):
    """
    Base class that wires authentication and stubs out the company / audit layer.

    Patches applied in setUp():
      1. UserData._get_user_company  — returns self.company for all utils
      2. AuditLogMixin.log_action    — no-op
      3. AuditLogMixin._get_changes  — returns {}
    """

    # @classmethod
    # def setUpTestData(cls):
    #     from snapshot.models import CompanyModelSnapShot
    #     cls.company = CompanyModelSnapShot.objects.create(
    #         company_name="Test Company",
    #     )

    def setUp(self):
        from snapshot.models import CompanyModelSnapShot
        self.company = CompanyModelSnapShot.objects.create(
            company_name="Test Company",
        )
        self.client = APIClient()

        # Fake authenticated user; IsAuthenticated only checks request.user.is_authenticated
        user = MagicMock()
        user.is_authenticated = True
        self.client.force_authenticate(user=user)

        # Patch 1 – company resolution used by every utils class
        company_patch = patch(
            "system_manager.user_data_utils.UserData._get_user_company",
            return_value=self.company,
        )
        self.mock_get_company = company_patch.start()
        self.addCleanup(company_patch.stop)

        # Patch 2 – company resolution used by the posting viewset
        posting_company_patch = patch(
            "asset_management.views.asset_posting_viewset._get_user_company",
            return_value=self.company,
        )
        self.mock_posting_company = posting_company_patch.start()
        self.addCleanup(posting_company_patch.stop)

        # Patch 3 – audit log (avoid coupling to audit app)
        audit_patch = patch("audit.mixins.AuditLogMixin.log_action", return_value=None)
        audit_patch.start()
        self.addCleanup(audit_patch.stop)

        changes_patch = patch("audit.mixins.AuditLogMixin._get_changes", return_value={})
        changes_patch.start()
        self.addCleanup(changes_patch.stop)

    # ------------------------------------------------------------------
    # Factory helpers
    # ------------------------------------------------------------------

    def make_category(self, name="Heavy Equipment"):
        return AssetCategory.objects.create(
            company=self.company,
            name=name,
            code_prefix=name[:3].upper(),
            default_useful_life_months=60,
            default_residual_value=Decimal("0"),
            depreciation_method=DepreciationMethod.STRAIGHT_LINE,
        )

    def make_sub_category(self, category, name="Excavators"):
        return AssetSubCategory.objects.create(
            category=category,
            name=name,
            code_prefix=name[:3].upper(),
        )

    def make_asset(self, category, sub_category=None, name="Test Asset",
                   status=AssetStatus.DRAFT, purchase_cost=Decimal("100000")):
        return Asset.objects.create(
            company=self.company,
            category=category,
            sub_category=sub_category,
            name=name,
            status=status,
            purchase_cost=purchase_cost,
        )

    def make_field_requirement(self, category, field_name=AssetField.SERIAL_NO,
                                requirement=FieldRequirementLevel.REQUIRED,
                                sub_category=None):
        return AssetFieldRequirement.objects.create(
            category=category,
            sub_category=sub_category,
            field_name=field_name,
            requirement=requirement,
        )

    def make_work_log(self, asset, work_date=None):
        return AssetWorkLog.objects.create(
            asset=asset,
            work_date=work_date or datetime.date(2024, 1, 10),
            run_hours=Decimal("8"),
        )

    def make_fuel_log(self, asset, work_log=None):
        return AssetFuelLog.objects.create(
            asset=asset,
            work_log=work_log,
            fuel_date=datetime.date(2024, 1, 10),
            fuel_type=FuelTypes.DIESEL,
            quantity=Decimal("50"),
            unit=FuelUnits.LITER,
            rate_per_unit=Decimal("1.5"),
            total_cost=Decimal("75"),
        )

    def make_maintenance_plan(self, asset, name="Oil Change"):
        return AssetMaintenancePlan.objects.create(
            asset=asset,
            name=name,
            interval_days=90,
        )

    def make_meter_reading(self, asset, value="100", meter_type=MeterType.HOUR_METER):
        return AssetMeterReading.objects.create(
            asset=asset,
            meter_type=meter_type,
            reading_value=Decimal(value),
        )


# ===========================================================================
# Category
# ===========================================================================

class AssetCategoryAPITests(AssetManagementBaseTest):

    def _list_url(self):
        return reverse("asset_management:asset-category-list-categories")

    def _detail_url(self, pk):
        return reverse("asset_management:asset-category-get-category", kwargs={"pk": pk})

    def _create_url(self):
        return reverse("asset_management:asset-category-create-category")

    def _update_url(self, pk):
        return reverse("asset_management:asset-category-update-category", kwargs={"pk": pk})

    def _delete_url(self, pk):
        return reverse("asset_management:asset-category-delete-category", kwargs={"pk": pk})

    # list

    def test_list_categories_returns_200(self):
        self.make_category("Vehicles")
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_list_categories_only_returns_company_categories(self):
        cat = self.make_category("Vehicles")
        response = self.client.get(self._list_url())
        ids = [item["id"] for item in response.data]
        self.assertIn(cat.id, ids)

    def test_list_categories_empty_returns_empty_list(self):
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    # detail

    def test_get_category_returns_correct_object(self):
        cat = self.make_category("Land")
        response = self.client.get(self._detail_url(cat.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], cat.pk)
        self.assertEqual(response.data["name"], "Land")

    def test_get_category_not_found_returns_400(self):
        response = self.client.get(self._detail_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


    # update

    def test_update_category_returns_200(self):
        cat = self.make_category("Old Name")
        response = self.client.put(
            self._update_url(cat.pk),
            {"name": "New Name"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "New Name")

    def test_update_category_not_found_returns_400(self):
        response = self.client.put(self._update_url(99999), {"name": "X"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # delete

    def test_delete_category_returns_204(self):
        cat = self.make_category("Temp Category")
        response = self.client.delete(self._delete_url(cat.pk))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetCategory.objects.filter(pk=cat.pk).exists())

    def test_delete_category_with_assets_returns_400(self):
        cat = self.make_category("Equipment")
        self.make_asset(cat)
        response = self.client.delete(self._delete_url(cat.pk))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    def test_delete_category_with_sub_categories_returns_400(self):
        cat = self.make_category("Heavy Eq")
        self.make_sub_category(cat, "Cranes")
        response = self.client.delete(self._delete_url(cat.pk))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_category_not_found_returns_400(self):
        response = self.client.delete(self._delete_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ===========================================================================
# Sub-Category
# ===========================================================================

class AssetSubCategoryAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")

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

    # list

    def test_list_sub_categories_returns_200(self):
        self.make_sub_category(self.category, "Excavators")
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    # detail

    def test_get_sub_category_returns_correct_object(self):
        sub = self.make_sub_category(self.category, "Cranes")
        response = self.client.get(self._detail_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Cranes")
        self.assertEqual(response.data["category"], self.category.pk)

    def test_get_sub_category_not_found_returns_400(self):
        response = self.client.get(self._detail_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # update

    def test_update_sub_category_returns_200(self):
        sub = self.make_sub_category(self.category, "Old Sub")
        response = self.client.put(
            self._update_url(sub.pk),
            {"name": "New Sub"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "New Sub")

    def test_update_sub_category_changing_category_returns_400(self):
        sub = self.make_sub_category(self.category, "Cranes")
        other_cat = self.make_category("Vehicles")
        response = self.client.put(
            self._update_url(sub.pk),
            {"category": other_cat.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # delete

    def test_delete_sub_category_returns_204(self):
        sub = self.make_sub_category(self.category, "Temp Sub")
        response = self.client.delete(self._delete_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetSubCategory.objects.filter(pk=sub.pk).exists())

    def test_delete_sub_category_with_assets_returns_400(self):
        sub = self.make_sub_category(self.category, "With Assets")
        self.make_asset(self.category, sub_category=sub)
        response = self.client.delete(self._delete_url(sub.pk))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ===========================================================================
# Field Requirements
# ===========================================================================

class AssetFieldRequirementAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
        self.sub = self.make_sub_category(self.category, "Excavators")

    def _list_url(self):
        return reverse(
            "asset_management:asset-field-requirement-list-requirements",
            kwargs={"category_pk": self.category.pk},
        )

    def _set_url(self):
        return reverse(
            "asset_management:asset-field-requirement-set-requirement",
            kwargs={"category_pk": self.category.pk},
        )

    def _bulk_url(self):
        return reverse(
            "asset_management:asset-field-requirement-bulk-set",
            kwargs={"category_pk": self.category.pk},
        )

    def _delete_url(self, pk):
        return reverse(
            "asset_management:asset-field-requirement-delete-requirement",
            kwargs={"category_pk": self.category.pk, "pk": pk},
        )

    def _schema_url(self):
        return reverse(
            "asset_management:asset-field-requirement-get-schema",
            kwargs={"category_pk": self.category.pk},
        )

    # list

    def test_list_requirements_returns_200(self):
        self.make_field_requirement(self.category, AssetField.SERIAL_NO)
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_list_requirements_filtered_by_category(self):
        req = self.make_field_requirement(self.category, AssetField.SERIAL_NO)
        response = self.client.get(self._list_url() + f"?category={self.category.pk}")
        ids = [item["id"] for item in response.data]
        self.assertIn(req.pk, ids)

    def test_list_requirements_filtered_by_sub_category(self):
        self.make_field_requirement(self.category, AssetField.SERIAL_NO)
        sub_req = AssetFieldRequirement.objects.create(
            sub_category=self.sub,
            field_name=AssetField.CHASSIS_NO,
            requirement=FieldRequirementLevel.REQUIRED,
        )
        response = self.client.get(self._list_url() + f"?sub_category={self.sub.pk}")
        ids = [item["id"] for item in response.data]
        self.assertIn(sub_req.pk, ids)

    # set (create or update a single requirement)

    def test_set_requirement_creates_new_returns_200(self):
        payload = {
            "category": self.category.pk,
            "field_name": AssetField.SERIAL_NO,
            "requirement": FieldRequirementLevel.REQUIRED,
        }
        response = self.client.post(self._set_url(), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["field_name"], AssetField.SERIAL_NO)
        self.assertEqual(response.data["requirement"], FieldRequirementLevel.REQUIRED)

    # bulk-set

    def test_bulk_set_requirements_returns_200(self):
        payload = {
            "category": self.category.pk,
            "requirements": [
                {"field_name": AssetField.SERIAL_NO, "requirement": FieldRequirementLevel.REQUIRED},
                {"field_name": AssetField.BRAND, "requirement": FieldRequirementLevel.OPTIONAL},
            ],
        }
        response = self.client.post(self._bulk_url(), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

    def test_bulk_set_requirements_empty_list_returns_400(self):
        payload = {"category": self.category.pk, "requirements": []}
        response = self.client.post(self._bulk_url(), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bulk_set_requirements_item_missing_field_name_returns_400(self):
        payload = {
            "category": self.category.pk,
            "requirements": [{"requirement": "REQUIRED"}],
        }
        response = self.client.post(self._bulk_url(), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bulk_set_requirements_is_idempotent(self):
        """Calling bulk-set twice with the same data should not fail."""
        payload = {
            "category": self.category.pk,
            "requirements": [
                {"field_name": AssetField.SERIAL_NO, "requirement": FieldRequirementLevel.REQUIRED},
            ],
        }
        r1 = self.client.post(self._bulk_url(), payload, format="json")
        r2 = self.client.post(self._bulk_url(), payload, format="json")
        self.assertEqual(r1.status_code, status.HTTP_200_OK)
        self.assertEqual(r2.status_code, status.HTTP_200_OK)

    # delete

    def test_delete_requirement_returns_204(self):
        req = self.make_field_requirement(self.category, AssetField.SERIAL_NO)
        response = self.client.delete(self._delete_url(req.pk))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(AssetFieldRequirement.objects.filter(pk=req.pk).exists())

    def test_delete_requirement_not_found_returns_400(self):
        response = self.client.delete(self._delete_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ===========================================================================
# Asset
# ===========================================================================

class AssetAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")

    def _list_url(self):
        return reverse("asset_management:asset-list-assets")

    def _detail_url(self, pk):
        return reverse("asset_management:asset-get-asset", kwargs={"pk": pk})

    def _create_url(self):
        return reverse("asset_management:asset-create-asset")

    def _update_url(self, pk):
        return reverse("asset_management:asset-update-asset", kwargs={"pk": pk})

    def _delete_url(self, pk):
        return reverse("asset_management:asset-delete-asset", kwargs={"pk": pk})

    def _change_status_url(self, pk):
        return reverse("asset_management:asset-change-status", kwargs={"pk": pk})

    def _assign_url(self, pk):
        return reverse("asset_management:asset-assign-asset", kwargs={"pk": pk})

    def _assignments_url(self, pk):
        return reverse("asset_management:asset-list-assignments", kwargs={"pk": pk})

    # list

    def test_list_assets_returns_200(self):
        self.make_asset(self.category)
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_list_assets_filtered_by_status(self):
        active_asset = self.make_asset(self.category, status=AssetStatus.ACTIVE,
                                       name="Active Asset")
        self.make_asset(self.category, name="Draft Asset")
        response = self.client.get(self._list_url() + f"?status={AssetStatus.ACTIVE}")
        ids = [item["id"] for item in response.data]
        self.assertIn(active_asset.pk, ids)
        for item in response.data:
            self.assertEqual(item["status"], AssetStatus.ACTIVE)

    def test_list_assets_filtered_by_category(self):
        asset = self.make_asset(self.category)
        other_cat = self.make_category("Vehicles")
        self.make_asset(other_cat, name="Truck")
        response = self.client.get(self._list_url() + f"?category={self.category.pk}")
        ids = [item["id"] for item in response.data]
        self.assertIn(asset.pk, ids)
        for item in response.data:
            self.assertEqual(item["category"], self.category.pk)

    # detail


    def test_get_asset_not_found_returns_400(self):
        response = self.client.get(self._detail_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # create

    def test_create_asset_missing_category_returns_400(self):
        response = self.client.post(self._create_url(), {"name": "Asset"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


    # update

    def test_update_asset_cannot_change_category(self):
        asset = self.make_asset(self.category)
        other_cat = self.make_category("Vehicles")
        response = self.client.put(
            self._update_url(asset.pk), {"category": other_cat.pk}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_asset_not_found_returns_400(self):
        response = self.client.put(self._update_url(99999), {"name": "X"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # delete

    def test_delete_active_asset_returns_400(self):
        asset = self.make_asset(self.category, status=AssetStatus.ACTIVE)
        response = self.client.delete(self._delete_url(asset.pk))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_asset_not_found_returns_400(self):
        response = self.client.delete(self._delete_url(99999))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # change-status

    def test_change_status_missing_status_field_returns_400(self):
        asset = self.make_asset(self.category)
        response = self.client.patch(self._change_status_url(asset.pk), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_change_status_terminal_disposed_returns_400(self):
        asset = self.make_asset(self.category, status=AssetStatus.DISPOSED)
        response = self.client.patch(
            self._change_status_url(asset.pk),
            {"status": AssetStatus.ACTIVE},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # assign

    def test_assign_asset_returns_201(self):
        asset = self.make_asset(self.category)
        response = self.client.post(
            self._assign_url(asset.pk), {"notes": "Site A"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("id", response.data)

    def test_assign_asset_closes_previous_open_assignment(self):
        asset = self.make_asset(self.category)
        AssetAssignment.objects.create(asset=asset, notes="Old")
        self.client.post(self._assign_url(asset.pk), {"notes": "New"}, format="json")
        open_count = AssetAssignment.objects.filter(
            asset=asset, assigned_to__isnull=True
        ).count()
        self.assertEqual(open_count, 1)

    def test_assign_asset_not_found_returns_400(self):
        response = self.client.post(self._assign_url(99999), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # list assignments

    def test_list_assignments_returns_200(self):
        asset = self.make_asset(self.category)
        AssetAssignment.objects.create(asset=asset, notes="First")
        response = self.client.get(self._assignments_url(asset.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_list_assignments_empty_returns_empty_list(self):
        asset = self.make_asset(self.category)
        response = self.client.get(self._assignments_url(asset.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [])


# ===========================================================================
# Meter Readings
# ===========================================================================

class AssetMeterReadingAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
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


# ===========================================================================
# Work Logs
# ===========================================================================

class AssetWorkLogAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
        self.asset = self.make_asset(self.category)

    def _list_url(self):
        return reverse(
            "asset_management:asset-work-log-list-work-logs",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _detail_url(self, pk):
        return reverse(
            "asset_management:asset-work-log-get-work-log",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _create_url(self):
        return reverse(
            "asset_management:asset-work-log-create-work-log",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _update_url(self, pk):
        return reverse(
            "asset_management:asset-work-log-update-work-log",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _delete_url(self, pk):
        return reverse(
            "asset_management:asset-work-log-delete-work-log",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )


# ===========================================================================
# Fuel Logs
# ===========================================================================

class AssetFuelLogAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
        self.asset = self.make_asset(self.category)

    def _list_url(self):
        return reverse(
            "asset_management:asset-fuel-log-list-fuel-logs",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _detail_url(self, pk):
        return reverse(
            "asset_management:asset-fuel-log-get-fuel-log",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _create_url(self):
        return reverse(
            "asset_management:asset-fuel-log-create-fuel-log",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _delete_url(self, pk):
        return reverse(
            "asset_management:asset-fuel-log-delete-fuel-log",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _summary_url(self):
        return reverse(
            "asset_management:asset-fuel-log-fuel-summary",
            kwargs={"asset_pk": self.asset.pk},
        )



# ===========================================================================
# Maintenance Plans
# ===========================================================================

class AssetMaintenancePlanAPITests(AssetManagementBaseTest):

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
        self.asset = self.make_asset(self.category)

    def _list_url(self):
        return reverse(
            "asset_management:asset-maintenance-plan-list-plans",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _detail_url(self, pk):
        return reverse(
            "asset_management:asset-maintenance-plan-get-plan",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _create_url(self):
        return reverse(
            "asset_management:asset-maintenance-plan-create-plan",
            kwargs={"asset_pk": self.asset.pk},
        )

    def _update_url(self, pk):
        return reverse(
            "asset_management:asset-maintenance-plan-update-plan",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )

    def _delete_url(self, pk):
        return reverse(
            "asset_management:asset-maintenance-plan-delete-plan",
            kwargs={"asset_pk": self.asset.pk, "pk": pk},
        )


# ===========================================================================
# GL Posting
# ===========================================================================

class AssetGLPostingAPITests(AssetManagementBaseTest):
    """
    Tests for the posting viewset.

    AssetPostingService requires a full accounting stack.
    We mock it entirely so these tests focus on:
      - correct request routing and validation in the viewset
      - double-post guard (AssetGLLink check)
      - required field validation
    """

    def setUp(self):
        super().setUp()
        self.category = self.make_category("Heavy Equipment")
        self.asset = self.make_asset(self.category)

        # Mock _get_account so we don't need real Account records
        from accounting.models import Account
        self.mock_account = MagicMock(spec=Account)
        self.mock_account.pk = 1

        account_patch = patch(
            "asset_management.views.asset_posting_viewset._get_account",
            return_value=self.mock_account,
        )
        account_patch.start()
        self.addCleanup(account_patch.stop)

        # Mock the service so we don't need the full accounting stack
        mock_je = MagicMock()
        mock_je.doc_no = "JE-001"

        service_patch = patch(
            "asset_management.views.asset_posting_viewset.AssetPostingService",
            return_value=MagicMock(
                post_acquisition=MagicMock(return_value=mock_je),
                post_depreciation=MagicMock(return_value=mock_je),
                post_fuel=MagicMock(return_value=mock_je),
                post_maintenance=MagicMock(return_value=mock_je),
                post_disposal=MagicMock(return_value=mock_je),
            ),
        )
        service_patch.start()
        self.addCleanup(service_patch.stop)

    def _url(self, action):
        return reverse(
            f"asset_management:asset-posting-{action}",
            kwargs={"asset_pk": self.asset.pk},
        )

    # post-acquisition

    def test_post_acquisition_returns_201(self):
        response = self.client.post(
            self._url("post-acquisition"),
            {"credit_account": 1, "post_date": "2024-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("message", response.data)

    def test_post_acquisition_missing_post_date_returns_400(self):
        response = self.client.post(
            self._url("post-acquisition"), {"credit_account": 1}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # post-depreciation

    def test_post_depreciation_returns_201(self):
        response = self.client.post(
            self._url("post-depreciation"),
            {"depreciation_amount": "5000", "post_date": "2024-01-31"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_depreciation_missing_amount_returns_400(self):
        response = self.client.post(
            self._url("post-depreciation"), {"post_date": "2024-01-31"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_depreciation_missing_post_date_returns_400(self):
        response = self.client.post(
            self._url("post-depreciation"), {"depreciation_amount": "5000"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # post-fuel

    def test_post_fuel_returns_201(self):
        fuel_log = self.make_fuel_log(self.asset)
        response = self.client.post(
            self._url("post-fuel"),
            {"fuel_log_id": fuel_log.pk, "credit_account": 1},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_fuel_missing_fuel_log_id_returns_400(self):
        response = self.client.post(
            self._url("post-fuel"), {"credit_account": 1}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_fuel_invalid_fuel_log_returns_400(self):
        response = self.client.post(
            self._url("post-fuel"),
            {"fuel_log_id": 99999, "credit_account": 1},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


    # post-maintenance

    def test_post_maintenance_returns_201(self):
        wo = AssetWorkOrder.objects.create(
            asset=self.asset,
            maintenance_type=MaintenanceType.PREVENTIVE,
            status=WorkOrderStatus.COMPLETED,
            total_cost=Decimal("5000.00"),
        )
        response = self.client.post(
            self._url("post-maintenance"),
            {"work_order_id": wo.pk, "credit_account": 1},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_maintenance_missing_work_order_id_returns_400(self):
        response = self.client.post(
            self._url("post-maintenance"), {"credit_account": 1}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_maintenance_invalid_work_order_returns_400(self):
        response = self.client.post(
            self._url("post-maintenance"),
            {"work_order_id": 99999, "credit_account": 1},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # post-disposal

    def test_post_disposal_returns_201(self):
        response = self.client.post(
            self._url("post-disposal"),
            {"post_date": "2024-06-01", "accumulated_depreciation": "20000"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_post_disposal_missing_accumulated_depreciation_returns_400(self):
        response = self.client.post(
            self._url("post-disposal"), {"post_date": "2024-06-01"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_disposal_already_disposed_asset_returns_400(self):
        asset = self.make_asset(self.category, status=AssetStatus.DISPOSED, name="Disposed")
        url = reverse(
            "asset_management:asset-posting-post-disposal",
            kwargs={"asset_pk": asset.pk},
        )
        response = self.client.post(
            url,
            {"post_date": "2024-06-01", "accumulated_depreciation": "10000"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # gl-links

    def test_gl_links_returns_200(self):
        response = self.client.get(self._url("gl-links"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)

    def test_gl_links_invalid_asset_returns_400(self):
        url = reverse(
            "asset_management:asset-posting-gl-links",
            kwargs={"asset_pk": 99999},
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ===========================================================================
# Asset code generation (unit tests, no HTTP)
# ===========================================================================

class AssetCodeGenerationTests(AssetManagementBaseTest):

    # @classmethod
    # def setUpTestData(cls):
    def setUp(self):
        from snapshot.models import CompanyModelSnapShot
        self.company = CompanyModelSnapShot.objects.create(
            company_name="Test Company",
        )
        super().setUpTestData()
        self.cat = AssetCategory.objects.create(
            company=self.company,
            name="IT Equipment",
            code_prefix="ITE",
            default_useful_life_months=36,
            default_residual_value=Decimal("0"),
            depreciation_method=DepreciationMethod.STRAIGHT_LINE,
        )
        self.sub = AssetSubCategory.objects.create(
            category=self.cat,
            name="Servers",
            code_prefix="SRV",
        )

    def test_code_sequence_padded_to_four_digits(self):
        code = Asset.generate_code(self.cat, None)
        seq_part = code.split("-")[-1]
        self.assertEqual(len(seq_part), 4)


# ===========================================================================
# Field requirement resolution (unit tests, no HTTP)
# ===========================================================================

class FieldRequirementResolutionTests(AssetManagementBaseTest):

    # @classmethod
    # def setUpTestData(cls):
    def setUp(self):
        from snapshot.models import CompanyModelSnapShot
        self.company = CompanyModelSnapShot.objects.create(
            company_name="Test Company",
        )
        super().setUpTestData()
        self.cat = AssetCategory.objects.create(
            company=self.company,
            name="Land",
            code_prefix="LND",
            default_useful_life_months=0,
            default_residual_value=Decimal("0"),
            depreciation_method=DepreciationMethod.STRAIGHT_LINE,
        )
        self.sub = AssetSubCategory.objects.create(
            category=self.cat, name="Farm", code_prefix="FRM"
        )
        # Category-level: land_area = REQUIRED
        AssetFieldRequirement.objects.create(
            category=self.cat,
            field_name=AssetField.LAND_AREA,
            requirement=FieldRequirementLevel.REQUIRED,
        )
        # Sub-category override: land_area = OPTIONAL
        AssetFieldRequirement.objects.create(
            sub_category=self.sub,
            field_name=AssetField.LAND_AREA,
            requirement=FieldRequirementLevel.OPTIONAL,
        )

    def test_category_level_requirement_applied(self):
        level = AssetFieldRequirement.resolve(self.cat, None, AssetField.LAND_AREA)
        self.assertEqual(level, FieldRequirementLevel.REQUIRED)

    def test_sub_category_overrides_category_level(self):
        level = AssetFieldRequirement.resolve(self.cat, self.sub, AssetField.LAND_AREA)
        self.assertEqual(level, FieldRequirementLevel.OPTIONAL)

    def test_unset_field_defaults_to_optional(self):
        level = AssetFieldRequirement.resolve(self.cat, None, AssetField.IP_ADDRESS)
        self.assertEqual(level, FieldRequirementLevel.OPTIONAL)

    def test_get_schema_for_returns_all_assetfield_values(self):
        schema = AssetFieldRequirement.get_schema_for(self.cat)
        for field in AssetField:
            self.assertIn(field.value, schema)

    def test_get_schema_for_applies_sub_category_overrides(self):
        schema = AssetFieldRequirement.get_schema_for(self.cat, self.sub)
        # Sub says OPTIONAL, category says REQUIRED → sub wins
        self.assertEqual(schema[AssetField.LAND_AREA], FieldRequirementLevel.OPTIONAL)
