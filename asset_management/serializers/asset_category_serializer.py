from rest_framework import serializers
from .asset_field_requirement_serializer import AssetFieldRequirementCategoryDetailsSerializer
from ..models import (
    AssetCategory,
    Asset,
    DepreciationMethod
)

class AssetCategoryDetailsSerializer(serializers.ModelSerializer):
    asset_field_requirements = serializers.SerializerMethodField()

    class Meta:
        model=AssetCategory
        fields=[
            'id','company','name','description','code_prefix','category_type',
            'default_is_depreciable','default_depreciation_method',
            'default_useful_life_months','default_residual_percent',
            'default_depreciation_rate','default_convention',
            'asset_field_requirements'
        ]
        read_only_fields = ["id"]
    
    def get_asset_field_requirements(self, obj):
        qs =  obj.field_requirements.filter(sub_category__isnull=True)
        return AssetFieldRequirementCategoryDetailsSerializer(qs, many=True).data

class AssetCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    sub_category_counts = serializers.SerializerMethodField()
    asset_count = serializers.SerializerMethodField()

    class Meta:
        model = AssetCategory
        fields = ["id", "name", "code_prefix", "default_is_depreciable", "default_depreciation_method", "sub_category_counts", "asset_count"]

    def get_sub_category_counts(self,obj):
        return obj.sub_categories.all().count()
    
    def get_asset_count(self,obj):
        asset_count= Asset.objects.filter(category=obj).count()
        return asset_count

class AssetCategoryCreateUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model=AssetCategory
        fields=[
            'company','name','description','category_type',
            'default_is_depreciable','default_depreciation_method',
            'default_useful_life_months','default_residual_percent',
            'default_depreciation_rate','default_convention',
        ]

    def validate(self, data):
        rate_methods = {
            DepreciationMethod.REDUCING_BALANCE,
            DepreciationMethod.FIXED_PERCENTAGE,
        }
        method = data.get(
            'default_depreciation_method',
            getattr(self.instance, 'default_depreciation_method', None)
        )
        rate = data.get(
            'default_depreciation_rate',
            getattr(self.instance, 'default_depreciation_rate', None)
        )
        if method in rate_methods and not rate:
            raise serializers.ValidationError({
                "default_depreciation_rate": f"Annual rate is required for {method}."
            })
        return data