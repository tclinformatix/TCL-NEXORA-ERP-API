from rest_framework import serializers
from .models import (
    AssetAssignment,
    AssetAccountingProfile,
    AssetWorkOrder, AssetWorkOrderPart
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
