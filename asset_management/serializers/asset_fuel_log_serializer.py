from rest_framework import serializers
from ..models import AssetFuelLog


class AssetFuelLogDetailSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name",read_only=True)
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = AssetFuelLog
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
            "fuel_date",
            "fuel_type",
            "quantity",
            "unit",
            "rate_per_unit",
            "total_cost",
            "supplier", "supplier_name",
            "slip_no",
            "notes",
            "can_delete"
        ]
        read_only_fields = ["id"]

    def get_can_delete(self,obj):
        return obj.can_delete()[0]


class AssetFuelLogListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name",read_only=True)
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = AssetFuelLog
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
            "fuel_date",
            "fuel_type",
            "quantity",
            "unit",
            "rate_per_unit",
            "total_cost",
            "supplier", "supplier_name",
            "slip_no",
            "can_delete"
        ]

    def get_can_delete(self,obj):
        return obj.can_delete()[0]

class AssetFuelLogCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetFuelLog
        fields = [
            "asset",
            "fuel_date",
            "fuel_type",
            "quantity",
            "unit",
            "rate_per_unit",
            "supplier",
            "slip_no",
            "notes",
        ]

    def create(self, validated_data):
        validated_data["total_cost"] = (
            validated_data["quantity"] * validated_data["rate_per_unit"]
        )
        return super().create(validated_data)


class AssetFuelLogUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetFuelLog
        fields = [
            "fuel_date",
            "fuel_type",
            "quantity",
            "unit",
            "rate_per_unit",
            "supplier",
            "slip_no",
            "notes",
        ]

    def update(self, instance, validated_data):
        quantity = validated_data.get("quantity", instance.quantity)
        rate_per_unit = validated_data.get("rate_per_unit", instance.rate_per_unit)
        validated_data["total_cost"] = quantity * rate_per_unit
        return super().update(instance, validated_data)
