from rest_framework import serializers
from ..models import AssetWorkLog


class AssetWorkLogDetailSerializer(serializers.ModelSerializer):
    asset_code       = serializers.CharField(source="asset.asset_code", read_only=True)
    operator_name    = serializers.CharField(source="operator.employee_full_name", read_only=True, default=None)
    project_name     = serializers.CharField(source="project.project_name", read_only=True, default=None)
    cost_center_name = serializers.CharField(source="cost_center.cost_center_name", read_only=True, default=None)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "asset_meter_reading",
            "asset_fuel_reading",
            "work_date",
            "start_time", "end_time",
            "start_meter", "end_meter",
            "run_hours",
            "project", "project_name",
            "cost_center", "cost_center_name",
            "operator", "operator_name",
            "work_description",
            "remarks",
        ]
        read_only_fields = ["id"]


class AssetWorkLogListSerializer(serializers.ModelSerializer):
    asset_code       = serializers.CharField(source="asset.asset_code", read_only=True)
    operator_name    = serializers.CharField(source="operator.employee_full_name", read_only=True, default=None)
    project_name     = serializers.CharField(source="project.project_name", read_only=True, default=None)
    cost_center_name = serializers.CharField(source="cost_center.cost_center_name", read_only=True, default=None)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "work_date",
            "start_time", "end_time",
            "run_hours",
            "project", "project_name",
            "cost_center", "cost_center_name",
            "operator", "operator_name",
        ]


class AssetWorkLogCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetWorkLog
        fields = [
            "asset",
            "asset_meter_reading",
            "asset_fuel_reading",
            "work_date",
            "start_time", "end_time",
            "start_meter", "end_meter",
            "run_hours",
            "project",
            "cost_center",
            "operator",
            "work_description",
            "remarks",
        ]

    def validate_asset_meter_reading(self,value):
        if not value:
            raise serializers.ValidationError("Asset Meter Reading is required")
        return value
    
    def validate_asset_fuel_reading(self,value):
        if not value:
            raise serializers.ValidationError("Asset Fuel Reading is required")
        return value


class AssetWorkLogUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetWorkLog
        fields = [
            "asset_meter_reading",
            "asset_fuel_reading",
            "work_date",
            "start_time", "end_time",
            "start_meter", "end_meter",
            "run_hours",
            "project",
            "cost_center",
            "operator",
            "work_description",
            "remarks",
        ]

    def validate_asset_meter_reading(self,value):
        if not value:
            raise serializers.ValidationError("Asset Meter Reading is required")
        return value
    
    def validate_asset_fuel_reading(self,value):
        if not value:
            raise serializers.ValidationError("Asset Fuel Reading is required")
        return value
