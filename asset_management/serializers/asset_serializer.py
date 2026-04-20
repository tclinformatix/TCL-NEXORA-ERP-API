from rest_framework import serializers
from ..models import (
    Asset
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