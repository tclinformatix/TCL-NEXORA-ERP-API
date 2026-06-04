from rest_framework import serializers
from ..models import AssetMaintenancePlan
from django.utils import timezone

class AssetMaintenancePlanDetailSerializer(serializers.ModelSerializer):
    asset_name      = serializers.CharField(source="asset.name",read_only=True)
    asset_code     = serializers.CharField(source="asset.asset_code", read_only=True)
    next_due_date  = serializers.DateField(read_only=True)
    next_due_hours = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    status = serializers.SerializerMethodField()

    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "id", "asset", "asset_code",
            "name",
            "asset_name",
            "interval_days",
            "interval_hours",
            "last_service_date",
            "last_service_hour_meter",
            "active",
            "next_due_date",
            "next_due_hours",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_status(self,obj):
        return obj.get_status_display()


class AssetMaintenancePlanListSerializer(serializers.ModelSerializer):
    asset_name     = serializers.CharField(source="asset.name",read_only=True)
    asset_code     = serializers.CharField(source="asset.asset_code", read_only=True)
    next_due_date  = serializers.DateField(read_only=True)
    next_due_hours = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = AssetMaintenancePlan
        fields = [
            "id", "asset", "asset_code",
            "asset_name",            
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

    def validate_last_service_date(self, value):
        """Ensure last_service_date is not in the future"""
        if value and value > timezone.now().date():
            raise serializers.ValidationError(
                "Last service date cannot be in the future. "
                "Please provide today's date or a past date."
            )
        return value

    def validate(self, attrs):
        interval_days = attrs.get(
            "interval_days",
            getattr(self.instance, "interval_days", None)
        )

        interval_hours = attrs.get(
            "interval_hours",
            getattr(self.instance, "interval_hours", None)
        )
        if bool(interval_days) == bool(interval_hours):
            raise serializers.ValidationError({
                "interval": (
                    "Provide either interval days or interval hours, "
                    "but not both."
                )
            })
        return attrs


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
    
    def validate_last_service_date(self, value):
        """Ensure last_service_date is not in the future"""
        if value and value > timezone.now().date():
            raise serializers.ValidationError(
                "Last service date cannot be in the future. "
                "Please provide today's date or a past date."
            )
        return value

    def validate(self, attrs):
        interval_days = attrs.get(
            "interval_days",
            getattr(self.instance, "interval_days", None)
        )

        interval_hours = attrs.get(
            "interval_hours",
            getattr(self.instance, "interval_hours", None)
        )
        if bool(interval_days) == bool(interval_hours):
            raise serializers.ValidationError({
                "interval": (
                    "Provide either interval days or interval hours, "
                    "but not both."
                )
            })
        return attrs
