from rest_framework import serializers
from ..models import (
    AssetSubCategory
)

class AssetSubCategoryDetailSerializer(serializers.ModelSerializer):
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


class AssetSubCategoryCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model=AssetSubCategory
        fields=[
            "category","name","description"
        ]

    def validate_category(self, value):
        if not value:
            raise serializers.ValidationError("Category cannot be empty.")
        return value