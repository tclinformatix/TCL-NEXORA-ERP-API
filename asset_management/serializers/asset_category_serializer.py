from rest_framework import serializers
from .asset_field_requirement_serializer import AssetFieldRequirementCategoryDetailsSerializer
from .asset_sub_category_serializer import AssetSubCategoryListSerializer
from .asset_serializer import AssetListSerializer
from ..models import (
    AssetCategory,
    AssetSubCategory,
    Asset
)

class AssetCategoryDetailsSerializer(serializers.ModelSerializer):
    asset_field_requirements = serializers.SerializerMethodField()
    sub_category_list = serializers.SerializerMethodField()
    asset_list = serializers.SerializerMethodField()
    
    class Meta:
        model=AssetCategory
        fields=[
            'id','company','name','description','code_prefix',
            'default_useful_life_months','default_residual_value',
            'depreciation_method','depreciation_rate_annual',
            'asset_field_requirements',"sub_category_list",
            "asset_list"
        ]
        read_only_fields = ["id"]
    
    def get_asset_field_requirements(self, obj):
        qs =  obj.field_requirements.filter(sub_category__isnull=True)
        return AssetFieldRequirementCategoryDetailsSerializer(qs, many=True).data
    
    def get_sub_category_list(self,obj):
        sub_categories = AssetSubCategory.objects.filter(category=obj).order_by('-created_at')
        return AssetSubCategoryListSerializer(sub_categories,many=True).data
    
    def get_asset_list(self,obj):
        asset = Asset.objects.filter(category=obj).order_by('-created_at')
        return AssetListSerializer(asset,many=True).data

class AssetCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    sub_category_counts = serializers.SerializerMethodField()
    asset_count = serializers.SerializerMethodField()

    class Meta:
        model = AssetCategory
        fields = ["id", "name", "code_prefix", "depreciation_method","sub_category_counts","asset_count"]

    def get_sub_category_counts(self,obj):
        return obj.sub_categories.all().count()
    
    def get_asset_count(self,obj):
        asset_count= Asset.objects.filter(category=obj).count()
        return asset_count

class AssetCategoryCreateUpdateSerializer(serializers.ModelSerializer):
    
    class Meta:
        model=AssetCategory
        fields=[
            'company','name','description',
            'default_useful_life_months','default_residual_value',
            'depreciation_method','depreciation_rate_annual',
        ]