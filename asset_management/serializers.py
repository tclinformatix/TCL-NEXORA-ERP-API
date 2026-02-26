from rest_framework import serializers
from .models import (
    AssetCategory,AssetSubCategory,Asset,
    AssetAssignment,
    AssetAccountingProfile,AssetFieldRequirement,
    AssetMeterReading,AssetWorkLog,AssetFuelLog,
    AssetMaintenancePlan, AssetWorkOrder, AssetWorkOrderPart
)

class AssetCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model=AssetCategory
        fields=[
            'id','company','name','code_prefix','description',
            'default_useful_life_months','default_residual_value',
            'depreciation_method','depreciation_rate_annual',
        ]
        read_only_fields = ["id"]

class AssetCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    class Meta:
        model = AssetCategory
        fields = ["id", "name", "code_prefix", "depreciation_method"]

class AssetSubCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model=AssetSubCategory
        fields=[
            "id","category","name","code_prefix","description"
        ]

class AssetSubCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    class Meta:
        model=AssetSubCategory
        fields=[
            "id","category","name","code_prefix"
        ]
class AssetFieldRequirementSerializer(serializers.ModelSerializer):
    category_name     = serializers.CharField(source="category.name",     read_only=True, allow_null=True)
    sub_category_name = serializers.CharField(source="sub_category.name", read_only=True, allow_null=True)

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "id",
            "category", "category_name",
            "sub_category", "sub_category_name",
            "field_name", "requirement",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        """Mirror model clean() so errors surface as 400 not 500."""
        category     = attrs.get("category")
        sub_category = attrs.get("sub_category")

        if not category and not sub_category:
            raise serializers.ValidationError(
                "Either category or sub_category must be provided."
            )
        if category and sub_category and sub_category.category_id != category.id:
            raise serializers.ValidationError(
                "The sub-category does not belong to the selected category."
            )
        return attrs
    
class AssetSerializer(serializers.ModelSerializer):
    category_name=serializers.CharField(source="category.name",read_only=True)
    company_name=serializers.CharField(source="company.company_name",read_only=True)
    
    effective_useful_life=serializers.IntegerField(source="effective_useful_life_months",read_only=True)
    effective_residual_value  = serializers.DecimalField(
        source="effective_residual_value", max_digits=14, decimal_places=2, read_only=True
    )
    effective_depreciation_method = serializers.CharField(
        source="effective_depreciation_method", read_only=True
    )
    class Meta:
        model = Asset
        fields = [
            "id", "company", "company_name",
            "asset_code", "name", "category", "category_name",
            "status",
            "brand", "model", "serial_no", "chassis_no",
            "purchase_date", "purchase_cost", "warranty_end_date",
            "useful_life_months", "residual_value",
            "depreciation_method", "depreciation_rate_annual",
            "effective_useful_life", "effective_residual_value", "effective_depreciation_method",
            "current_location", "project", "custodian",
            "created_at",
        ]
        read_only_fields = ["id", "asset_code", "company", "created_at"]

class AssetListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list / table views."""
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Asset
        fields = [
            "id", "asset_code", "name", "category", "category_name",
            "status", "purchase_cost", "purchase_date",
            "current_location", "custodian",
        ]

class AssetAssignmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetAssignment
        fields = [
            "id", "asset", "assigned_from", "assigned_to",
            "location", "project", "operator", "notes",
        ]
        read_only_fields = ["id", "assigned_from"]

class AssetAccountingProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetAccountingProfile
        fields = [
            "id", "category",
            "fixed_asset_account", "accumulated_depreciation_account",
            "depreciation_expense_account", "maintenance_expense_account",
            "fuel_expense_account", "gain_on_disposal_account",
            "loss_on_disposal_account", "is_active",
        ]
        read_only_fields = ["id"]

class AssetMeterReadingSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)

    class Meta:
        model = AssetMeterReading
        fields = [
            "id", "asset", "asset_code",
            "meter_type", "reading_at", "reading_value", "source_note",
        ]
        read_only_fields = ["id", "reading_at"]


class AssetWorkLogSerializer(serializers.ModelSerializer):
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "work_date",
            "start_time", "end_time",
            "start_meter", "end_meter",
            "run_hours",
            "project", "cost_center", "operator",
            "work_description", "remarks",
        ]
        read_only_fields = ["id"]


class AssetWorkLogListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "work_date", "run_hours",
            "project", "operator",
        ]

class AssetFuelLogSerializer(serializers.ModelSerializer):
    asset_code    = serializers.CharField(source="asset.asset_code", read_only=True)
    work_log_date = serializers.DateField(source="work_log.work_date", read_only=True)

    class Meta:
        model = AssetFuelLog
        fields = [
            "id", "asset", "asset_code",
            "work_log", "work_log_date",
            "fuel_date", "fuel_type",
            "quantity", "unit", "rate_per_unit", "total_cost",
            "supplier", "slip_no", "notes",
        ]
        read_only_fields = ["id", "total_cost"]

class AssetFuelLogListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list / report views."""
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)

    class Meta:
        model = AssetFuelLog
        fields = [
            "id", "asset", "asset_code",
            "fuel_date", "fuel_type",
            "quantity", "unit", "total_cost",
            "work_log",
        ]
        
class AssetMaintenancePlanSerializer(serializers.ModelSerializer):
    asset_code   = serializers.CharField(source="asset.asset_code", read_only=True)
    next_due_date  = serializers.DateField(read_only=True)
    next_due_hours = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "id", "asset", "asset_code",
            "name",
            "interval_days", "interval_hours",
            "last_service_date", "last_service_hour_meter",
            "active",
            "next_due_date", "next_due_hours",
        ]
        read_only_fields = ["id"]


class AssetWorkOrderPartSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetWorkOrderPart
        fields = [
            "id", "work_order",
            "part_name", "part_number",
            "quantity", "unit_cost", "total_cost",
            "supplier", "notes",
        ]
        read_only_fields = ["id", "total_cost"]


class AssetWorkOrderSerializer(serializers.ModelSerializer):
    asset_code       = serializers.CharField(source="asset.asset_code", read_only=True)
    parts            = AssetWorkOrderPartSerializer(many=True, read_only=True)

    class Meta:
        model = AssetWorkOrder
        fields = [
            "id", "asset", "asset_code",
            "maintenance_plan",
            "wo_number", "maintenance_type", "status",
            "description", "failure_details",
            "scheduled_date", "started_at", "completed_at",
            "downtime_hours",
            "assigned_to", "vendor_name",
            "labor_cost", "parts_cost", "external_cost", "total_cost",
            "project", "cost_center",
            "remarks",
            "created_at", "updated_at",
            "parts",
        ]
        read_only_fields = ["id", "wo_number", "total_cost", "created_at", "updated_at"]


class AssetWorkOrderListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)

    class Meta:
        model = AssetWorkOrder
        fields = [
            "id", "asset", "asset_code",
            "wo_number", "maintenance_type", "status",
            "scheduled_date", "total_cost", "downtime_hours",
        ]
