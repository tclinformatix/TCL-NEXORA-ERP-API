from rest_framework import serializers
from .asset_field_requirement_serializer import AssetFieldRequirementCategoryDetailsSerializer
from ..models import (
    AssetCategory
)

class AssetCategoryDetailsSerializer(serializers.ModelSerializer):
    asset_field_requirements = AssetFieldRequirementCategoryDetailsSerializer(source='field_requirements',many=True,read_only=True)
    class Meta:
        model=AssetCategory
        fields=[
            'id','company','name','description','code_prefix',
            'default_useful_life_months','default_residual_value',
            'depreciation_method','depreciation_rate_annual',
            'asset_field_requirements'
        ]
        read_only_fields = ["id"]

class AssetCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    class Meta:
        model = AssetCategory
        fields = ["id", "name", "code_prefix", "depreciation_method"]

class AssetCategoryCreateUpdateSerializer(serializers.ModelSerializer):
    
    class Meta:
        model=AssetCategory
        fields=[
            'company','name','description',
            'default_useful_life_months','default_residual_value',
            'depreciation_method','depreciation_rate_annual',
        ]