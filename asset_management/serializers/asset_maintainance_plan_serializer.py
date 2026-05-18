from rest_framework import serializers
from ..models import AssetMaintenancePlan


class AssetMaintenancePlanDetailSerializer(serializers.ModelSerializer):
    asset_code     = serializers.CharField(source="asset.asset_code", read_only=True)
    next_due_date  = serializers.DateField(read_only=True)
    next_due_hours = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "id", "asset", "asset_code",
            "name",
            "interval_days",
            "interval_hours",
            "last_service_date",
            "last_service_hour_meter",
            "active",
            "next_due_date",
            "next_due_hours",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class AssetMaintenancePlanListSerializer(serializers.ModelSerializer):
    asset_code     = serializers.CharField(source="asset.asset_code", read_only=True)
    next_due_date  = serializers.DateField(read_only=True)
    next_due_hours = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "id", "asset", "asset_code",
            "name",
            "interval_days",
            "interval_hours",
            "last_service_date",
            "last_service_hour_meter",
            "active",
            "next_due_date",
            "next_due_hours",
        ]


class AssetMaintenancePlanCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "asset",
            "name",
            "interval_days",
            "interval_hours",
            "last_service_date",
            "last_service_hour_meter",
            "active",
        ]


class AssetMaintenancePlanUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "name",
            "interval_days",
            "interval_hours",
            "last_service_date",
            "last_service_hour_meter",
            "active",
        ]
