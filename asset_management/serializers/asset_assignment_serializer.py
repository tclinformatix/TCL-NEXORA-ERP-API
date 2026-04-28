from rest_framework import serializers
from ..models import (AssetAssignment)


class AssetAssignmentListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information']

    def get_asset_assignment_status(self,obj):
        return obj.get_status_display()
    
    def get_requester_information(self,obj):
        if obj.request:
            return {
                'employee_id':obj.request.requester.employee_id,
                'employee_full_name':obj.request.requester.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display()
            }