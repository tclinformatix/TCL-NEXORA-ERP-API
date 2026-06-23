from django.db.models import Sum
from rest_framework import serializers
from ..models import BOQBudgetVersion, BOQBudgetingLine


############################## BOQBudgetVersion List Serializer ###############################
class BOQBudgetVersionListSerializer(serializers.ModelSerializer):

    budget_header_title = serializers.CharField(source='budget_header.title',read_only=True)

    class Meta:
        model = BOQBudgetVersion
        fields = [
            'id','budget_header_title','version_no','created_at'
        ]
    
############################## BOQBudgetVersion Detail Serializer ###############################
class BOQBudgetVersionDetailSerializer(serializers.ModelSerializer):

    budget_header_title = serializers.CharField(source='budget_header.title',read_only=True)
    created_by = serializers.SerializerMethodField()
    total_planned_quantity = serializers.SerializerMethodField()
    total_planned_cost = serializers.SerializerMethodField()

    class Meta:
        model = BOQBudgetVersion
        fields = [
            'id','budget_header_title','version_no','description','created_by','created_at',
            'total_planned_quantity','total_planned_cost'
        ]

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name,
                'company_name':obj.created_by.company_name
            }

    def get_total_planned_quantity(self, obj):
        result = BOQBudgetingLine.objects.filter(version_id=obj).aggregate(total=Sum('planned_quantity'))
        return result['total'] or 0

    def get_total_planned_cost(self, obj):
        result = BOQBudgetingLine.objects.filter(version_id=obj).aggregate(total=Sum('planned_cost'))
        return result['total'] or 0
        
############################## BOQBudgetVersion Create Serializer ###############################
class BOQBudgetVersionCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetVersion
        fields = [
            'budget_header','description','created_by'
        ]

    def validate_budget_header(self,value):
        """Validate Boq Budget Header"""
        if not value:
            raise serializers.ValidationError("BOQBudget Header is required.")
        return value
    
    def validate_created_by(self,value):
        """Validate Created by"""
        if not value:
            raise serializers.ValidationError("BOQBudgetiung Header needs to be created by a User")
        return value
        
############################## BOQBudgetingHeader Update Serializer ###############################
class BOQBudgetVersionUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetVersion
        fields = [
            'description'
        ]

    