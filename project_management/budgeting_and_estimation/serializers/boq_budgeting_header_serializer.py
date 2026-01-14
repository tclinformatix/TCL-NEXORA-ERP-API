from rest_framework import serializers
from ..models import BOQBudgetingHeader


############################## BOQBudgetingHeader List Serializer ###############################
class BOQBudgetingHeaderListSerializer(serializers.ModelSerializer):

    boq_header_code = serializers.CharField(source='boq_header.code',read_only=True)
    boq_header_project_code = serializers.CharField(source='boq_header.project.project_code')
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'id','title','boq_header_code','boq_header_project_code',
            'status_display','created_at'
        ]

############################## BOQBudgetingHeader Detail Serializer ###############################
class BOQBudgetingHeaderDetailSerializer(serializers.ModelSerializer):

    boq_header_code = serializers.CharField(source='boq_header.code',read_only=True)
    boq_header_project_code = serializers.CharField(source='boq_header.project.project_code')
    boq_header_project_name = serializers.CharField(source='boq_header.project.project_name',read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'id','title','boq_header_code','boq_header_project_code','boq_header_project_name',
            'status_display','created_at','created_by'
        ]

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name,
                'company_name':obj.created_by.company_name
            }
        
############################## BOQBudgetingHeader Create Serializer ###############################
class BOQBudgetingHeaderCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'title','boq_header','created_by'
        ]
    
    def validate_title(self,value):
        """Validate title """
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        return value.strip()
    
    def validate_boq_header(self,value):
        """Validate Boq Budgeting Header"""
        if not value:
            raise serializers.ValidationError("BOQBudgeting Header is required.")
        return value
    
    def validate_created_by(self,value):
        """Validate Created by"""
        if not value:
            raise serializers.ValidationError("BOQBudgetiung Header needs to be created by a User")
        return value
        
############################## BOQBudgetingHeader Update Serializer ###############################
class BOQBudgetingHeaderUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BOQBudgetingHeader
        fields = [
            'title'
        ]
    
    def validate_title(self,value):
        """Validate title """
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        return value.strip()


    