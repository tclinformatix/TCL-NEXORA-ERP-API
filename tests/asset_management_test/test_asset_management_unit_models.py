"""
Asset Management — Unit Tests (Model Layer)
============================================
Tests model methods, properties, and computed fields in isolation.
No HTTP requests, no views, no serializers touched.

What is tested here:
  - Asset.generate_code()           → auto asset code sequence & format
  - Asset.full_prefix                → code prefix with/without sub-category
  - Asset.effective_*               → depreciation fallback chain (asset → category)
  - AssetCategory.__str__
  - AssetCategory unique_together   → DB constraint
  - AssetFieldRequirement.resolve() → sub-category overrides category overrides default
  - AssetFieldRequirement.get_schema_for() → full field schema dict
  - AssetWorkOrder.wo_number        → auto-generated WO number
  - AssetWorkOrder.total_cost       → auto-summed from labor + parts + external
  - AssetMaintenancePlan.next_due_date   → last_service_date + interval_days
  - AssetMaintenancePlan.next_due_hours  → last_service_hour_meter + interval_hours

Run with:
    python manage.py test asset_management.tests.test_asset_management_unit_models --keepdb -v 2
"""

from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model

User = get_user_model()


class AssetManagementUnitBaseTestCase(TestCase):
    """
    Shared DB fixtures for all model unit tests.
    Creates the minimum required objects:  company → category → sub_category → asset
    """

    def setUp(self):
        from snapshot.models import CompanyModelSnapShot
        from asset_management.models import AssetCategory, AssetSubCategory, Asset, DepreciationMethod, AssetStatus

        self.company = CompanyModelSnapShot.objects.create(company_name="Unit Test Co")

        self.category = AssetCategory.objects.create(
            company=self.company,
            name="Heavy Equipment",
            code_prefix="HEA",
            default_useful_life_months=60,
            default_residual_value=Decimal("0.00"),
            depreciation_method=DepreciationMethod.STRAIGHT_LINE,
        )

        self.sub_category = AssetSubCategory.objects.create(
            category=self.category,
            name="Excavator",
            code_prefix="EXC",
        )

        self.asset = Asset.objects.create(
            company=self.company,
            name="CAT 320",
            category=self.category,
            sub_category=self.sub_category,
            status=AssetStatus.DRAFT,
            purchase_cost=Decimal("500000.00"),
        )


# ==============================================================================
# Asset model
# ==============================================================================
class AssetCodeGenerationTest(AssetManagementUnitBaseTestCase):
    """Asset.generate_code() — format and sequential numbering."""

    def test_code_format_with_sub_category(self):
        self.assertTrue(self.asset.asset_code.startswith("HEA-EXC-"))

    def test_code_format_without_sub_category(self):
        from asset_management.models import Asset
        asset = Asset.objects.create(
            company=self.company,
            name="No Sub Asset",
            category=self.category,
        )
        self.assertRegex(asset.asset_code, r"^HEA-\d{4}$")

    def test_code_sequence_increments(self):
        from asset_management.models import Asset
        # self.asset already created with seq 0001
        a2 = Asset.objects.create(
            company=self.company, name="Second",
            category=self.category, sub_category=self.sub_category,
        )
        seq1 = int(self.asset.asset_code.split("-")[-1])
        seq2 = int(a2.asset_code.split("-")[-1])
        self.assertEqual(seq2, seq1 + 1)

    def test_sub_category_and_no_sub_category_sequences_are_independent(self):
        from asset_management.models import Asset
        # Asset without sub-category should have its own counter starting at 0001
        a_no_sub = Asset.objects.create(
            company=self.company, name="No Sub",
            category=self.category,
        )
        self.assertRegex(a_no_sub.asset_code, r"^HEA-\d{4}$")
        # Should not interfere with HEA-EXC-* sequence
        self.assertTrue(self.asset.asset_code.startswith("HEA-EXC-"))

    def test_generate_code_returns_string(self):
        from asset_management.models import Asset
        code = Asset.generate_code(self.category, self.sub_category)
        self.assertIsInstance(code, str)


class AssetFullPrefixTest(AssetManagementUnitBaseTestCase):
    """Asset.full_prefix property."""

    def test_full_prefix_with_sub_category(self):
        self.assertEqual(self.asset.full_prefix, "HEA-EXC")

    def test_full_prefix_without_sub_category(self):
        self.asset.sub_category = None
        self.assertEqual(self.asset.full_prefix, "HEA")

    def test_full_prefix_is_uppercase(self):
        self.assertEqual(self.asset.full_prefix, self.asset.full_prefix.upper())


class AssetEffectiveDepreciationTest(AssetManagementUnitBaseTestCase):
    """Asset.effective_* properties — fallback chain: asset → category."""

    def test_effective_useful_life_falls_back_to_category(self):
        self.asset.useful_life_months = None
        self.assertEqual(
            self.asset.effective_useful_life_months,
            self.category.default_useful_life_months,
        )

    def test_effective_useful_life_uses_asset_override(self):
        self.asset.useful_life_months = 24
        self.assertEqual(self.asset.effective_useful_life_months, 24)

    def test_effective_residual_value_falls_back_to_category(self):
        self.asset.residual_value = None
        self.assertEqual(
            self.asset.effective_residual_value,
            self.category.default_residual_value,
        )

    def test_effective_residual_value_uses_asset_override(self):
        self.asset.residual_value = Decimal("25000.00")
        self.assertEqual(self.asset.effective_residual_value, Decimal("25000.00"))

    def test_effective_depreciation_method_falls_back_to_category(self):
        self.asset.depreciation_method = None
        self.assertEqual(
            self.asset.effective_depreciation_method,
            self.category.depreciation_method,
        )

    def test_effective_depreciation_method_uses_asset_override(self):
        self.asset.depreciation_method = "DIMINISHING"
        self.assertEqual(self.asset.effective_depreciation_method, "DIMINISHING")

    def test_effective_depreciation_rate_falls_back_to_category(self):
        self.asset.depreciation_rate_annual = None
        self.assertEqual(
            self.asset.effective_depreciation_rate_annual,
            self.category.depreciation_rate_annual,
        )

    def test_effective_depreciation_rate_uses_asset_override(self):
        self.asset.depreciation_rate_annual = Decimal("20.00")
        self.assertEqual(self.asset.effective_depreciation_rate_annual, Decimal("20.00"))


class AssetStrRepresentationTest(AssetManagementUnitBaseTestCase):
    """Asset.__str__"""

    def test_str_includes_asset_code(self):
        self.assertIn(self.asset.asset_code, str(self.asset))

    def test_str_includes_name(self):
        self.assertIn("CAT 320", str(self.asset))


# ==============================================================================
# AssetCategory model
# ==============================================================================
class AssetCategoryModelTest(AssetManagementUnitBaseTestCase):
    """AssetCategory.__str__ and DB constraints."""

    def test_str_includes_code_prefix(self):
        self.assertIn("HEA", str(self.category))

    def test_str_includes_name(self):
        self.assertIn("Heavy Equipment", str(self.category))

    def test_code_prefix_auto_set_on_save(self):
        from asset_management.models import AssetCategory
        cat = AssetCategory.objects.create(
            company=self.company,
            name="Vehicles",
            code_prefix="VEH",
        )
        # save() overwrites code_prefix with first 3 chars of name
        self.assertEqual(cat.code_prefix, "Veh")

    def test_unique_together_company_and_name_raises_on_duplicate(self):
        from asset_management.models import AssetCategory
        with self.assertRaises(Exception):
            AssetCategory.objects.create(
                company=self.company,
                name="Heavy Equipment",   # duplicate
                code_prefix="HEA",
            )


# ==============================================================================
# AssetFieldRequirement model
# ==============================================================================
class AssetFieldRequirementResolveTest(AssetManagementUnitBaseTestCase):
    """AssetFieldRequirement.resolve() — priority chain."""

    def test_returns_optional_by_default_when_no_config_exists(self):
        from asset_management.models import AssetFieldRequirement
        level = AssetFieldRequirement.resolve(self.category, None, "brand")
        self.assertEqual(level, "OPTIONAL")

    def test_category_config_overrides_default(self):
        from asset_management.models import AssetFieldRequirement
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="serial_no",
            requirement="REQUIRED",
        )
        level = AssetFieldRequirement.resolve(self.category, None, "serial_no")
        self.assertEqual(level, "REQUIRED")

    def test_sub_category_config_overrides_category_config(self):
        from asset_management.models import AssetFieldRequirement
        # Category says REQUIRED
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="brand",
            requirement="REQUIRED",
        )
        # Sub-category says HIDDEN — should win
        AssetFieldRequirement.objects.create(
            category=self.category,
            sub_category=self.sub_category,
            field_name="brand",
            requirement="HIDDEN",
        )
        level = AssetFieldRequirement.resolve(self.category, self.sub_category, "brand")
        self.assertEqual(level, "HIDDEN")

    def test_sub_category_config_does_not_affect_other_sub_categories(self):
        from asset_management.models import AssetFieldRequirement, AssetSubCategory
        other_sub = AssetSubCategory.objects.create(
            category=self.category, name="Bulldozer", code_prefix="BUL"
        )
        AssetFieldRequirement.objects.create(
            category=self.category,
            sub_category=self.sub_category,
            field_name="chassis_no",
            requirement="REQUIRED",
        )
        # other_sub has no config — should fall through to OPTIONAL
        level = AssetFieldRequirement.resolve(self.category, other_sub, "chassis_no")
        self.assertEqual(level, "OPTIONAL")

    def test_hidden_requirement_level_resolved_correctly(self):
        from asset_management.models import AssetFieldRequirement
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="land_area",
            requirement="HIDDEN",
        )
        level = AssetFieldRequirement.resolve(self.category, None, "land_area")
        self.assertEqual(level, "HIDDEN")


class AssetFieldRequirementGetSchemaTest(AssetManagementUnitBaseTestCase):
    """AssetFieldRequirement.get_schema_for() — full schema dict."""

    def test_schema_contains_all_asset_fields(self):
        from asset_management.models import AssetFieldRequirement, AssetField
        schema = AssetFieldRequirement.get_schema_for(self.category)
        for field in AssetField:
            self.assertIn(field.value, schema, msg=f"Missing field: {field.value}")

    def test_schema_values_are_valid_requirement_levels(self):
        from asset_management.models import AssetFieldRequirement
        schema = AssetFieldRequirement.get_schema_for(self.category)
        valid = {"REQUIRED", "OPTIONAL", "HIDDEN"}
        for field_name, level in schema.items():
            self.assertIn(level, valid, msg=f"{field_name} has invalid level: {level}")

    def test_schema_reflects_configured_requirements(self):
        from asset_management.models import AssetFieldRequirement
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="serial_no",
            requirement="REQUIRED",
        )
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="land_area",
            requirement="HIDDEN",
        )
        schema = AssetFieldRequirement.get_schema_for(self.category)
        self.assertEqual(schema["serial_no"], "REQUIRED")
        self.assertEqual(schema["land_area"],  "HIDDEN")

    def test_schema_with_sub_category_applies_overrides(self):
        from asset_management.models import AssetFieldRequirement
        AssetFieldRequirement.objects.create(
            category=self.category,
            field_name="brand",
            requirement="REQUIRED",
        )
        AssetFieldRequirement.objects.create(
            category=self.category,
            sub_category=self.sub_category,
            field_name="brand",
            requirement="HIDDEN",
        )
        schema = AssetFieldRequirement.get_schema_for(self.category, self.sub_category)
        self.assertEqual(schema["brand"], "HIDDEN")


# ==============================================================================
# AssetWorkOrder model
# ==============================================================================
class AssetWorkOrderModelTest(AssetManagementUnitBaseTestCase):
    """AssetWorkOrder — wo_number auto-generation and total_cost calculation."""

    def test_wo_number_is_auto_generated_on_create(self):
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset, maintenance_type="PREVENTIVE"
        )
        self.assertTrue(wo.wo_number.startswith("WO-"))

    def test_wo_number_format_is_WO_YYYYMMDD_NNNN(self):
        import re
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset, maintenance_type="CORRECTIVE"
        )
        self.assertRegex(wo.wo_number, r"^WO-\d{8}-\d{4}$")

    def test_wo_number_sequence_increments_for_same_day(self):
        from asset_management.models import AssetWorkOrder
        wo1 = AssetWorkOrder.objects.create(asset=self.asset, maintenance_type="PREVENTIVE")
        wo2 = AssetWorkOrder.objects.create(asset=self.asset, maintenance_type="CORRECTIVE")
        seq1 = int(wo1.wo_number.split("-")[-1])
        seq2 = int(wo2.wo_number.split("-")[-1])
        self.assertEqual(seq2, seq1 + 1)

    def test_total_cost_is_sum_of_labor_parts_external(self):
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset,
            maintenance_type="CORRECTIVE",
            labor_cost=Decimal("500.00"),
            parts_cost=Decimal("200.00"),
            external_cost=Decimal("100.00"),
        )
        self.assertEqual(wo.total_cost, Decimal("800.00"))

    def test_total_cost_is_zero_by_default(self):
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset, maintenance_type="PREVENTIVE"
        )
        self.assertEqual(wo.total_cost, Decimal("0.00"))

    def test_total_cost_updates_when_labor_changes(self):
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset,
            maintenance_type="PREVENTIVE",
            labor_cost=Decimal("300.00"),
        )
        wo.labor_cost = Decimal("600.00")
        wo.save()
        self.assertEqual(wo.total_cost, Decimal("600.00"))

    def test_str_includes_wo_number_and_status(self):
        from asset_management.models import AssetWorkOrder
        wo = AssetWorkOrder.objects.create(
            asset=self.asset, maintenance_type="PREVENTIVE"
        )
        result = str(wo)
        self.assertIn(wo.wo_number, result)
        self.assertIn("OPEN", result)


# ==============================================================================
# AssetMaintenancePlan model
# ==============================================================================
class AssetMaintenancePlanModelTest(AssetManagementUnitBaseTestCase):
    """AssetMaintenancePlan.next_due_date and next_due_hours computed properties."""

    def test_next_due_date_is_last_service_date_plus_interval_days(self):
        from datetime import date
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="Monthly Check",
            interval_days=30,
            last_service_date=date(2024, 6, 1),
        )
        self.assertEqual(plan.next_due_date, date(2024, 7, 1))

    def test_next_due_date_is_none_when_no_last_service_date(self):
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="No History Plan",
            interval_days=30,
        )
        self.assertIsNone(plan.next_due_date)

    def test_next_due_date_is_none_when_no_interval_days(self):
        from datetime import date
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="No Interval Plan",
            last_service_date=date(2024, 6, 1),
        )
        self.assertIsNone(plan.next_due_date)

    def test_next_due_hours_is_last_meter_plus_interval_hours(self):
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="250h Service",
            interval_hours=Decimal("250.00"),
            last_service_hour_meter=Decimal("1000.00"),
        )
        self.assertEqual(plan.next_due_hours, Decimal("1250.00"))

    def test_next_due_hours_is_none_when_no_last_meter(self):
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="No History Hours Plan",
            interval_hours=Decimal("250.00"),
        )
        self.assertIsNone(plan.next_due_hours)

    def test_next_due_hours_is_none_when_no_interval_hours(self):
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="No Interval Hours",
            last_service_hour_meter=Decimal("500.00"),
        )
        self.assertIsNone(plan.next_due_hours)

    def test_str_includes_plan_name_and_asset_code(self):
        from asset_management.models import AssetMaintenancePlan
        plan = AssetMaintenancePlan.objects.create(
            asset=self.asset,
            name="Annual Service",
            interval_days=365,
        )
        result = str(plan)
        self.assertIn("Annual Service", result)
        self.assertIn(self.asset.asset_code, result)
