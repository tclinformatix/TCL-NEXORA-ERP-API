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
            depreciation_method=DepreciationMethod.STRAIGHT_LINE.value,
        )
        # add value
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

    # ── create ────────────────────────────────────────────────────────────────

    def test_create_category_returns_201(self):
        url = reverse("asset_management:asset-category-create-category")
        payload = {
            "name": "Production Plant",
            "code_prefix": "PP",
            "description": "All production machinery",
            "default_useful_life_months": 120,
            "default_residual_value": "5000.00",
            "depreciation_method": DepreciationMethod.STRAIGHT_LINE.value,
        }
        response = self.client.post(url, payload, format="json")
        print(response.status_code)
        print(response.data)
        print(response.content)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "Production Plant")
        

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

