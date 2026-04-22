from rest_framework import serializers
from ..models import (
    AssetSubCategory,
    AssetFieldRequirement,
    Asset
)
from .asset_field_requirement_serializer import AssetFieldRequirementCategoryDetailsSerializer
from .asset_field_requirement_serializer import AssetFieldRequirementSubCategoryDetailsSerializer
from .asset_serializer import AssetListSerializer

class AssetSubCategoryDetailSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name",read_only=True, allow_null=True)
    category_id = serializers.CharField(source="category.id",read_only=True, allow_null=True)
    inherited_field_requirements = serializers.SerializerMethodField()
    asset_sub_category_field_requirements = serializers.SerializerMethodField()
    asset_list = serializers.SerializerMethodField()
    
    class Meta:
        model=AssetSubCategory
        fields=[
            "id","name","category_name","category_id","name","code_prefix","description",
            "inherited_field_requirements","asset_sub_category_field_requirements",
            "asset_list"
        ]

    def get_asset_sub_category_field_requirements(self, obj):
        inherited_fields = AssetFieldRequirement.objects.filter(
            category=obj.category,
            sub_category__isnull=True
        ).values_list('field_name', flat=True)

        qs = AssetFieldRequirement.objects.filter(
            sub_category=obj
        ).exclude(
            field_name__in=inherited_fields
        ).order_by('-created_at')
        return AssetFieldRequirementSubCategoryDetailsSerializer(qs, many=True).data

    def get_inherited_field_requirements(self,obj):
        try:
            category = obj.category
            field_requirements_for_category = AssetFieldRequirement.objects.filter(category=category,sub_category__isnull=True).order_by('-created_at')
            return AssetFieldRequirementCategoryDetailsSerializer(field_requirements_for_category,many=True).data
        except Exception:
            raise

    def get_asset_list(self,obj):
        asset = Asset.objects.filter(sub_category=obj,category=obj.category).order_by('-created_at')
        return AssetListSerializer(asset,many=True).data

class AssetSubCategoryListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown / list views."""
    category_name = serializers.CharField(source="category.name",read_only=True, allow_null=True)
    asset_count = serializers.SerializerMethodField()

    class Meta:
        model=AssetSubCategory
        fields=[
            "id","category","category_name","name","code_prefix","asset_count"
        ]

    def get_asset_count(self,obj):
        asset_count = Asset.objects.filter(category=obj.category,sub_category=obj).count()
        return asset_count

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
    
class AssetSubCategoryUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model=AssetSubCategory
        fields=[
            "name","description"
        ]

    def validate_category(self, value):
        if not value:
            raise serializers.ValidationError("Category cannot be empty.")
        return value