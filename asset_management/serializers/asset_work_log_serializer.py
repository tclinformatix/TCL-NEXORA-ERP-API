from datetime import datetime, timedelta
from rest_framework import serializers
from ..models import AssetWorkLog


class AssetWorkLogDetailSerializer(serializers.ModelSerializer):
    asset_code       = serializers.CharField(source="asset.asset_code", read_only=True)
    asset_name       = serializers.CharField(source="asset.name",read_only=True)
    operator_name    = serializers.CharField(source="operator.employee_full_name", read_only=True, default=None)
    project_name     = serializers.CharField(source="project.project_name", read_only=True, default=None)
    cost_center_name = serializers.CharField(source="cost_center.cost_center_name", read_only=True, default=None)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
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
    asset_name       = serializers.CharField(source="asset.name",read_only=True)
    operator_name    = serializers.CharField(source="operator.employee_full_name", read_only=True, default=None)
    project_name     = serializers.CharField(source="project.project_name", read_only=True, default=None)
    cost_center_name = serializers.CharField(source="cost_center.cost_center_name", read_only=True, default=None)

    class Meta:
        model = AssetWorkLog
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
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
            "project",
            "cost_center",
            "operator",
            "work_description",
            "remarks",
        ]

    def validate_asset_meter_reading(self, value):
        if not value:
            raise serializers.ValidationError("Asset Meter Reading is required")
        return value

    def validate_asset_fuel_reading(self, value):
        if not value:
            raise serializers.ValidationError("Asset Fuel Reading is required")
        return value

    def validate(self, data):
        asset = data.get("asset")
        meter_reading = data.get("asset_meter_reading")
        fuel_reading = data.get("asset_fuel_reading")

        if asset and meter_reading and meter_reading.asset != asset:
            raise serializers.ValidationError(
                {"asset_meter_reading": "This meter reading does not belong to the selected asset."}
            )
        if asset and fuel_reading and fuel_reading.asset != asset:
            raise serializers.ValidationError(
                {"asset_fuel_reading": "This fuel log does not belong to the selected asset."}
            )

        start_time = data.get("start_time")
        end_time = data.get("end_time")
        if start_time and end_time:
            base = datetime(2000, 1, 1)
            start_dt = base + timedelta(hours=start_time.hour, minutes=start_time.minute, seconds=start_time.second)
            end_dt   = base + timedelta(hours=end_time.hour,   minutes=end_time.minute,   seconds=end_time.second)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)
            data["run_hours"] = round((end_dt - start_dt).total_seconds() / 3600, 4)

        return data


class AssetWorkLogUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetWorkLog
        fields = [
            "asset_meter_reading",
            "asset_fuel_reading",
            "work_date",
            "start_time", "end_time",
            "start_meter", "end_meter",
            "project",
            "cost_center",
            "operator",
            "work_description",
            "remarks",
        ]

    def validate_asset_meter_reading(self, value):
        if not value:
            raise serializers.ValidationError("Asset Meter Reading is required")
        return value

    def validate_asset_fuel_reading(self, value):
        if not value:
            raise serializers.ValidationError("Asset Fuel Reading is required")
        return value

    def validate(self, data):
        asset = self.instance.asset
        meter_reading = data.get("asset_meter_reading", self.instance.asset_meter_reading)
        fuel_reading = data.get("asset_fuel_reading", self.instance.asset_fuel_reading)

        if meter_reading and meter_reading.asset != asset:
            raise serializers.ValidationError(
                {"asset_meter_reading": "This meter reading does not belong to the selected asset."}
            )
        if fuel_reading and fuel_reading.asset != asset:
            raise serializers.ValidationError(
                {"asset_fuel_reading": "This fuel log does not belong to the selected asset."}
            )

        start_time = data.get("start_time", self.instance.start_time)
        end_time   = data.get("end_time",   self.instance.end_time)
        if start_time and end_time:
            base = datetime(2000, 1, 1)
            start_dt = base + timedelta(hours=start_time.hour, minutes=start_time.minute, seconds=start_time.second)
            end_dt   = base + timedelta(hours=end_time.hour,   minutes=end_time.minute,   seconds=end_time.second)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)
            data["run_hours"] = round((end_dt - start_dt).total_seconds() / 3600, 4)

        return data
