from rest_framework import serializers
from .models import (
    AssetAssignment,
    AssetAccountingProfile,
    AssetMeterReading,AssetWorkLog,AssetFuelLog,
    AssetMaintenancePlan, AssetWorkOrder, AssetWorkOrderPart
)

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
