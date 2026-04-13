from rest_framework import serializers
from ..models import (
    AssetFieldRequirement
)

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
    

class AssetFieldRequirementDetailsSerializer(serializers.ModelSerializer):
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
        print(attrs)
        instance = self.instance
        sub_category = attrs.get("sub_category")

        if sub_category and instance.category and sub_category.category_id != instance.category.id:
            raise serializers.ValidationError(
                "The sub-category does not belong to the selected category."
            )
        return attrs
    
class AssetFieldRequirementUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model  = AssetFieldRequirement
        fields = [
            "requirement"
        ]
        read_only_fields = ["id"]