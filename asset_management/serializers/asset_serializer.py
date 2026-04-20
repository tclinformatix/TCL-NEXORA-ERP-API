from rest_framework import serializers
from ..models import (
    Asset,
    AssetFieldRequirement
)

class AssetListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list / table views."""
    category_name = serializers.CharField(source="category.name", read_only=True)
    sub_category_name = serializers.CharField(source="sub_category.name",read_only=True)

    class Meta:
        model = Asset
        fields = [
            "id", "asset_code", "name", "category", "category_name",
            "sub_category","sub_category_name",
            "status", "purchase_cost", "purchase_date",
            "current_location", "custodian",
        ]

class AssetDetailsSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.company_name", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    sub_category_name = serializers.CharField(source="sub_category.name", read_only=True, default=None)
    current_location_name = serializers.CharField(source="current_location.location_name", read_only=True, default=None)
    project_name = serializers.CharField(source="project.name", read_only=True, default=None)
    custodian_name = serializers.CharField(source="custodian.employee_full_name", read_only=True, default=None)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    depreciation_method_display = serializers.CharField(source="get_depreciation_method_display", read_only=True)
    land_area_unit_display = serializers.CharField(source="get_land_area_unit_display", read_only=True)

    field_requirements = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = [
            # ── Core identity ────────────────────────────────────────────
            "id", "company", "company_name",
            "asset_code", "name",
            "category", "category_name",
            "sub_category", "sub_category_name",
            "status", "status_display",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no",
            "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "land_area_unit_display",
            "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Depreciation (asset-level overrides) ─────────────────────
            "useful_life_months", "residual_value",
            "depreciation_method", "depreciation_method_display",
            "depreciation_rate_annual",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "current_location_name",
            "project", "project_name",
            "custodian", "custodian_name",

            # ── Meta ─────────────────────────────────────────────────────
            "field_requirements",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "asset_code", "company", "created_at", "updated_at"]

    def get_field_requirements(self, obj):
        return AssetFieldRequirement.get_schema_for(obj.category, obj.sub_category)
    
class AssetCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Asset
        fields = [
            # ── Core (company & asset_code are auto-set) ─────────────────
            "name", "category", "sub_category", "status",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no", "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Depreciation overrides ───────────────────────────────────
            "useful_life_months", "residual_value",
            "depreciation_method", "depreciation_rate_annual",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "project", "custodian",
        ]
        

    def validate_sub_category(self, sub_category):
        """Ensure the sub_category belongs to the chosen category."""
        category = self.initial_data.get("category")

        if not sub_category:
            raise serializers.ValidationError("Sub Category is required")
        
        if sub_category and category and str(sub_category.category_id) != str(category):
            raise serializers.ValidationError(
                "Sub-category does not belong to the selected category."
            )
        return sub_category

    def validate(self, attrs):
        category = attrs.get("category")
        sub_category = attrs.get("sub_category")

        if not sub_category:
            raise serializers.ValidationError("Sub Category is required")

        if sub_category and sub_category.category_id != category.id:
            raise serializers.ValidationError(
                {"Sub-category does not belong to the selected category."}
            )
        return attrs

    def create(self, validated_data):
        return super().create(validated_data)

class AssetUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = Asset
        fields = [
            # ── Core (only name is editable) ─────────────────────────────
            "name","status",

            # ── General identification ───────────────────────────────────
            "brand", "model", "serial_no", "year_of_manufacture",

            # ── Vehicle & Heavy Machinery ────────────────────────────────
            "chassis_no", "engine_no",
            "registration_no", "registration_expiry",

            # ── Location / Land / Building ───────────────────────────────
            "address", "land_area", "land_area_unit", "gps_coordinates",

            # ── IT Equipment ─────────────────────────────────────────────
            "ip_address", "mac_address", "hostname", "os_version",

            # ── Machinery / Plant ────────────────────────────────────────
            "capacity", "capacity_unit",

            # ── Financial ────────────────────────────────────────────────
            "purchase_date", "purchase_cost", "warranty_end_date",

            # ── Insurance ────────────────────────────────────────────────
            "insurance_policy_no", "insurance_expiry", "insured_value",

            # ── Depreciation overrides ───────────────────────────────────
            "useful_life_months", "residual_value",
            "depreciation_method", "depreciation_rate_annual",

            # ── Assignment ───────────────────────────────────────────────
            "current_location", "project", "custodian",
        ]