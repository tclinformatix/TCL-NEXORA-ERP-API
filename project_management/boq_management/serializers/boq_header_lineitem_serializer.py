from rest_framework import serializers
from ..models import BOQHeaderLineItem
from ...budgeting_and_estimation.models import BOQBudgetingHeader

# ==================== BOQHeaderLineItems List Serializer ====================

class BOQHeaderLineItemsListSerializer(serializers.ModelSerializer):
    """List view serializer for BOQHeaderLineItems"""
    
    boq_header_title = serializers.CharField(source='boq_header.title',read_only=True)
    work_type = serializers.CharField(source='work_breakdown.work_type.work_type',read_only=True)
    work_breakdown_name = serializers.CharField(source='work_breakdown.name',read_only=True)
    work_breakdown_code = serializers.CharField(source='work_breakdown.code',read_only=True)
    unit = serializers.CharField(source='unit.name',read_only=True)
    boq_budgeting_header_pk = serializers.SerializerMethodField()

    class Meta:
        model = BOQHeaderLineItem
        fields = ['id','boq_header_title','work_type','work_breakdown_name','work_breakdown_code',
                  'code','description','unit','quantity','rate','estimated_cost','item_name','boq_budgeting_header_pk',
                  'reference_to_client_BOQ','created_at','updated_at']
        
    def get_boq_budgeting_header_pk(self,obj):
        boq_budgeting_header = BOQBudgetingHeader.objects.filter(boq_header_line=obj).last()
        if boq_budgeting_header:
            return boq_budgeting_header.pk
        return None


# ==================== BOQHeaderLineItems Detail Serializer ====================

class BOQHeaderLineItemsDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for BOQHeaderLineItems"""
    
    boq_header_title = serializers.CharField(source='boq_header.title',read_only=True)
    boq_header_version = serializers.CharField(source='boq_header.version',read_only=True)
    work_breakdown = serializers.SerializerMethodField()
    boq_header_pk = serializers.CharField(source='boq_header.pk',read_only=True)
    project_code = serializers.CharField(source='boq_header.project.project_code',read_only=True)
    
    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'id','boq_header_pk','project_code','boq_header_title','boq_header_version','work_breakdown',
            'code','description','unit','quantity','rate','estimated_cost','item_name','created_at', 'updated_at',
            'reference_to_client_BOQ'
        ]

    def get_work_breakdown(self,obj):
        if obj.work_breakdown:
            return {
                "pk":obj.work_breakdown.pk,
                "work_type":obj.work_breakdown.work_type.work_type,
                "name": obj.work_breakdown.name,
                "code": obj.work_breakdown.code
            }
        return {}
    


# ==================== BOQHeaderLineItems Create Serializer ====================

class BOQHeaderLineItemsCreateSerializer(serializers.ModelSerializer):
    """Create serializer for BOQHeader"""
    
    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'boq_header', 'work_breakdown', 'description', 'unit', 'quantity',
            'rate','estimated_cost','reference_to_client_BOQ','item_name','code'
        ]
        read_only_fields = ['code']
    
    def validate_item_name(self,value):
        if not value or not value.strip():
            raise serializers.ValidationError("Item name is required")
        return value.strip()
    
    def validate_description(self, value):
        """Validate description"""
        if not value or not value.strip():
            raise serializers.ValidationError("Description cannot be empty.")
        return value.strip()
    
    def validate_unit(self, value):
        if value is None:
            raise serializers.ValidationError("Unit is required.")
        return value
    
    def validate_quantity(self, value):
        """Validate quantity"""
        if value < 1:
            raise serializers.ValidationError("Quantity must be a positive integer.")
        return value
    
    def validate_rate(self, value):
        """Validate rate"""
        if value < 1:
            raise serializers.ValidationError("Rate must be a positive integer.")
        return value
    
    def validate_estimated_cost(self, value):
        """Validate estimated cost"""
        if value < 1:
            raise serializers.ValidationError("Estimated Cost must be a positive integer.")
        return value
    
    def create(self, validated_data):
        """Create BOQHeaderLineItem"""
        boq_header_lineitems = BOQHeaderLineItem(**validated_data)
        boq_header_lineitems.save()
        return boq_header_lineitems

    def validate_reference_to_client_BOQ(self,value):
        if value is None:
            raise serializers.ValidationError("Client BOQ Reference is required")
        return value


# ==================== BOQHeaderLineItems Update Serializer ====================

class BOQHeaderLineItemsUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for BOQHeaderLineItems"""
    
    
    class Meta:
        model = BOQHeaderLineItem
        fields = [
            'work_breakdown', 'description', 'unit', 'quantity',
            'rate','estimated_cost','reference_to_client_BOQ',
            'item_name'
        ]
        read_only_fields = ['code']

    def validate_item_name(self, value):
        """Validate item name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Item name cannot be empty.")
        return value.strip()
    
    def validate_description(self, value):
        """Validate description"""
        if not value or not value.strip():
            raise serializers.ValidationError("Description cannot be empty.")
        return value.strip()
    
    def validate_unit(self, value):
        if value is None:
            raise serializers.ValidationError("Unit is required.")
        return value
    
    def validate_quantity(self, value):
        """Validate quantity"""
        if value < 1:
            raise serializers.ValidationError("Quantity must be a positive integer.")
        return value
    
    def validate_rate(self, value):
        """Validate rate"""
        if value < 1:
            raise serializers.ValidationError("Rate must be a positive integer.")
        return value
    
    def validate_estimated_cost(self, value):
        """Validate estimated cost"""
        if value < 1:
            raise serializers.ValidationError("Estimated Cost must be a positive integer.")
        return value

    def validate_reference_to_client_BOQ(self,value):
        if value is None:
            raise serializers.ValidationError("Client BOQ Reference is required")
        return value
