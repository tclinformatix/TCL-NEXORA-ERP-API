from rest_framework import serializers
from ..models import (
    AssetFieldRequirement,
)
from ..utils.asset_field_requirement_utils import AssetFieldRequirementUtils

class AssetFieldRequirementCategoryDetailsSerializer(serializers.ModelSerializer):
    '''Serializer to get details requirements field for asset category'''
    category_name = serializers.CharField(source="category.name",read_only=True, allow_null=True)
    field_name = serializers.SerializerMethodField()
    requirement = serializers.SerializerMethodField()

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "id",
            "category", "category_name",
            "field_name", "requirement",
        ]
        read_only_fields = ["id"]

    def get_field_name(self,obj):
        if obj.field_name:
            return obj.get_field_name_display()
        return None
        
    def get_requirement(self,obj):
        if obj.requirement:
            return obj.get_requirement_display()
        return None
    
class AssetFieldRequirementSubCategoryDetailsSerializer(serializers.ModelSerializer):
    '''Serializer to get details requirements field for asset category'''
    sub_category_name = serializers.CharField(source="sub_category.name",read_only=True, allow_null=True)
    field_name = serializers.SerializerMethodField()
    requirement = serializers.SerializerMethodField()

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "id",
            "sub_category", "sub_category_name",
            "field_name", "requirement",
        ]
        read_only_fields = ["id"]

    def get_field_name(self,obj):
        if obj.field_name:
            return obj.get_field_name_display()
        return None
        
    def get_requirement(self,obj):
        if obj.requirement:
            return obj.get_requirement_display()
        return None
    

class AssetFieldRequirementDetailsSerializer(serializers.ModelSerializer):
    category_name     = serializers.CharField(source="category.name",     read_only=True, allow_null=True)
    sub_category_name = serializers.CharField(source="sub_category.name", read_only=True, allow_null=True)
    field_name = serializers.SerializerMethodField()

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "id",
            "category", "category_name",
            "sub_category", "sub_category_name",
            "field_name", "requirement",
        ]
        read_only_fields = ["id"]

    def get_field_name(self,obj):
        if obj.field_name:
            return obj.get_field_name_display()
        return None
        
    def get_requirement(self,obj):
        if obj.requirement:
            return obj.get_requirement_display()
        return None


class AssetFieldRequirementCreateSerializer(serializers.ModelSerializer):
    category_name     = serializers.CharField(source="category.name",     read_only=True, allow_null=True)
    sub_category_name = serializers.CharField(source="sub_category.name", read_only=True, allow_null=True)

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "id",
            "category", "category_name",
            "sub_category", "sub_category_name",
            "field_name", "requirement",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        sub_category = attrs.get("sub_category")
        category = attrs.get("category")
        field_name = attrs.get("field_name")

        # If assigning to a sub-category, block if parent category already defines this field
        if sub_category and field_name:
            parent_category = sub_category.category
            if AssetFieldRequirement.objects.filter(
                category=parent_category,
                sub_category__isnull=True,
                field_name=field_name
            ).exists():
                raise serializers.ValidationError({
                    "field_name": "This field is already defined at the parent category level and is inherited."
                })

        if sub_category and category and sub_category.category_id != category.id:
            raise serializers.ValidationError(
                "The sub-category does not belong to the selected category."
            )

        requirement = attrs.get("requirement")
        AssetFieldRequirementUtils._validate_work_log_dependencies(field_name, requirement, category, sub_category)

        return attrs


class AssetFieldRequirementUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "requirement"
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        instance = self.instance
        requirement = attrs.get("requirement", instance.requirement)
        AssetFieldRequirementUtils._validate_work_log_dependencies(
            instance.field_name,
            requirement,
            instance.category,
            instance.sub_category,
            exclude_id=instance.pk,
        )
        return attrs