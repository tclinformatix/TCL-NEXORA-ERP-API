from rest_framework import serializers
from ..models import AssetMeterReading


class AssetMeterReadingDetailSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name",read_only=True)
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = AssetMeterReading
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
            "meter_type",
            "reading_value",
            "reading_at",
            "source_note",
            "can_delete"
        ]
        read_only_fields = ["id", "reading_at"]

    def get_can_delete(self,obj):
        return obj.can_delete()[0]


class AssetMeterReadingListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source="asset.name",read_only=True)
    asset_code = serializers.CharField(source="asset.asset_code", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = AssetMeterReading
        fields = [
            "id", "asset", "asset_code",
            "asset_name",
            "meter_type",
            "reading_value",
            "reading_at",
            'can_delete'
        ]
    def get_can_delete(self,obj):
        return obj.can_delete()[0]


class AssetMeterReadingCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetMeterReading
        fields = [
            "asset",
            "meter_type",
            "reading_value",
            "source_note",
        ]

    # def validate(self, attrs):
    #     asset = attrs.get("asset")
    #     meter_type = attrs.get("meter_type")
    #     reading_value = attrs.get("reading_value")

    #     last = (
    #         AssetMeterReading.objects
    #         .filter(asset=asset, meter_type=meter_type)
    #         .order_by("-reading_at")
    #         .values_list("reading_value", flat=True)
    #         .first()
    #     )
    #     if last is not None and reading_value <= last:
    #         raise serializers.ValidationError({
    #             "reading_value": (
    #                 f"Reading value must be greater than the last recorded "
    #                 f"{meter_type} reading ({last})."
    #             )
    #         })
    #     return attrs


class AssetMeterReadingUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetMeterReading
        fields = [
            "meter_type",
            "reading_value",
            "source_note",
        ]

    # def validate(self, attrs):
    #     instance = self.instance
    #     meter_type = attrs.get("meter_type", instance.meter_type)
    #     reading_value = attrs.get("reading_value", instance.reading_value)

    #     last = (
    #         AssetMeterReading.objects
    #         .filter(asset=instance.asset, meter_type=meter_type)
    #         .exclude(pk=instance.pk)
    #         .order_by("-reading_at")
    #         .values_list("reading_value", flat=True)
    #         .first()
    #     )
    #     if last is not None and reading_value <= last:
    #         raise serializers.ValidationError({
    #             "reading_value": (
    #                 f"Reading value must be greater than the last recorded "
    #                 f"{meter_type} reading ({last})."
    #             )
    #         })
    #     return attrs
