from rest_framework import serializers
from ..models import (AssetAssignment)


class AssetAssignmentListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','operator_information']

    def get_asset_assignment_status(self,obj):
        return obj.get_status_display()
    
    def get_requester_information(self,obj):
        if obj.request:
            return {
                'employee_id':obj.request.requester.employee_id,
                'employee_full_name':obj.request.requester.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display()
            }
        return {}
    
    def get_operator_information(self,obj):
        if obj.operator:
            return {
                'employee_id':obj.request.requester.employee_id,
                'employee_full_name':obj.request.requester.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display()
            }
        return {}
        
class AssetAssignmentDetailsSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    location_information = serializers.SerializerMethodField()
    project_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','project_information','operator_information','notes','condition']

    def get_asset_assignment_status(self,obj):
        return obj.get_status_display()
    
    def get_requester_information(self,obj):
        if obj.request:
            return {
                'employee_id':obj.request.requester.employee_id,
                'employee_full_name':obj.request.requester.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display()
            }
        return {}

        
    def get_location_information(self,obj):
        if obj.location:
            return {
                'location_name':obj.location_name
            }
        return {}
        
    def get_project_information(self,obj):
        if obj.project:
            return {
                'project_code':obj.project_code,
                'project_name':obj.project_name
            }
        return {}
        
    def get_operator_information(self,obj):
        if obj.operator:
            return {
                'employee_id':obj.request.requester.employee_id,
                'employee_full_name':obj.request.requester.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display()
            }
        return {}
    

