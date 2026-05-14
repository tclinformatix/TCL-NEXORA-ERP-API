from rest_framework import serializers
from ..models import (
    AssetAssignment, Asset, AssetStatus,
    AssetRequest, AssetRequestStatus,
)
from snapshot.models import LocationModelSnapshot, EmployeeModelSnapshot
from project_management.models import Project

class AssetAssignmentListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['pk','asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','operator_information','asset_code']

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
                'employee_id':obj.operator.employee_id,
                'employee_full_name':obj.operator.employee_full_name,
                'asset_request_type':obj.request.get_request_type_display() if obj.request else ""
            }
        return {}
        
class AssetAssignmentDetailsSerializer(serializers.ModelSerializer):
    asset_information = serializers.SerializerMethodField()
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    location_information = serializers.SerializerMethodField()
    project_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['pk','asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','project_information','operator_information','notes','condition',
                  'location_information','asset_code','asset_information']
        
    def get_asset_information(self,obj):
        return {
            'asset_pk':obj.asset.pk,
            'asset_name':obj.asset.name
        }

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
                'employee_id':obj.operator.employee_id,
                'employee_full_name':obj.operator.employee_full_name
            }
        return {}
    

class AssetAssignmentCreateSerializer(serializers.ModelSerializer):
    asset    = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all())
    location = serializers.PrimaryKeyRelatedField(queryset=LocationModelSnapshot.objects.all(), required=False, allow_null=True)
    project  = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), required=False, allow_null=True)
    operator = serializers.PrimaryKeyRelatedField(queryset=EmployeeModelSnapshot.objects.all())
    request  = serializers.PrimaryKeyRelatedField(queryset=AssetRequest.objects.filter(status=AssetRequestStatus.APPROVED), required=False, allow_null=True)

    class Meta:
        model  = AssetAssignment
        fields = ['pk','asset', 'assigned_to', 'location', 'project', 'operator', 'notes', 'request', 'condition']

    def validate(self, data):
        req      = data.get('request')
        operator = data.get('operator')
        asset    = data.get('asset')

        if req and operator and req.requester.employee_id != operator.employee_id:
            raise serializers.ValidationError(
                {"operator": "Operator must match the request requester."}
            )

        if asset and asset.status not in [AssetStatus.IDLE, AssetStatus.ACTIVE]:
            raise serializers.ValidationError(
                {"asset": f"Asset must be idle or active to assign. Current status: {asset.get_status_display()}."}
            )

        return data
    
class AssetAssignmentUpdateSerializer(serializers.ModelSerializer):
    asset         = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all(), required=False)
    location      = serializers.PrimaryKeyRelatedField(queryset=LocationModelSnapshot.objects.all(), required=False, allow_null=True)
    project       = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), required=False, allow_null=True)
    assigned_from = serializers.DateField(required=False)

    class Meta:
        model  = AssetAssignment
        fields = ['pk','asset', 'assigned_from', 'assigned_to', 'location', 'project', 'notes', 'condition']

    def validate_asset(self, value):
        if value and value.status not in [AssetStatus.ASSIGNED]:
            raise serializers.ValidationError(
                f"Asset must be in Assigned status. Current status: {value.get_status_display()}."
            )
        return value
