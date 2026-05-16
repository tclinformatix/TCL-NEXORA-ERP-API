from rest_framework import serializers
from ..models import (
    AssetAssignment, Asset, AssetStatus,
    AssetRequest, AssetRequestStatus,
    AssetAssignmentStatus
)
from snapshot.models import LocationModelSnapshot, EmployeeModelSnapshot
from project_management.models import Project

class AssetAssignmentListSerializer(serializers.ModelSerializer):
    asset_name = serializers.CharField(source='asset.name',read_only=True)
    asset_code = serializers.CharField(source='asset.asset_code',read_only=True)
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()
    can_remove_assignment = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['pk','asset_name','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','operator_information','asset_code','can_remove_assignment']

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
    
    def get_can_remove_assignment(self,obj):
        if obj.status == AssetAssignmentStatus.ASSIGNED:
            return True
        return False
        
class AssetAssignmentDetailsSerializer(serializers.ModelSerializer):
    asset_information = serializers.SerializerMethodField()
    asset_assignment_status = serializers.SerializerMethodField()
    requester_information = serializers.SerializerMethodField()
    location_information = serializers.SerializerMethodField()
    project_information = serializers.SerializerMethodField()
    operator_information = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_remove_assignment = serializers.SerializerMethodField()

    class Meta:
        model = AssetAssignment
        fields = ['pk','assigned_from','assigned_to','asset_assignment_status',
                  'requester_information','project_information','operator_information','notes','condition',
                  'location_information','asset_information', 'can_edit', 'can_remove_assignment']
        
    def get_asset_information(self,obj):
        return {
            'asset_pk':obj.asset.pk,
            'asset_name':obj.asset.name,
            'asset_code':obj.asset.asset_code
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
                'location_name':obj.location.location_name
            }
        return {}
        
    def get_project_information(self,obj):
        if obj.project:
            return {
                'project_code':obj.project.project_code,
                'project_name':obj.project.project_name
            }
        return {}
        
    def get_operator_information(self,obj):
        if obj.operator:
            return {
                'employee_id':obj.operator.employee_id,
                'employee_full_name':obj.operator.employee_full_name
            }
        return {}
    
    def get_can_edit(self,obj):
        if obj.status == AssetAssignmentStatus.ASSIGNED:
            return True
        return False

    def get_can_remove_assignment(self,obj):
        if obj.status == AssetAssignmentStatus.ASSIGNED:
            return True
        return False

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
    
class AssetAssignmentCreateSerializerFromDetailPage(serializers.ModelSerializer):
    asset    = serializers.PrimaryKeyRelatedField(queryset=Asset.objects.all())
    location = serializers.PrimaryKeyRelatedField(queryset=LocationModelSnapshot.objects.all(), required=False, allow_null=True)
    project  = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), required=False, allow_null=True)
    operator = serializers.PrimaryKeyRelatedField(queryset=EmployeeModelSnapshot.objects.all(), required=False, allow_null=True)
    request  = serializers.PrimaryKeyRelatedField(queryset=AssetRequest.objects.filter(status=AssetRequestStatus.APPROVED), required=False, allow_null=True)

    class Meta:
        model  = AssetAssignment
        fields = ['pk','asset', 'assigned_to', 'location', 'project', 'operator', 'notes', 'request', 'condition']

    def validate(self, data):
        req   = data.get('request')
        asset = data.get('asset')

        if req:
            data['operator'] = req.requester
            data['project']  = req.project if req.request_type == 'PROJECT' else None

        if asset and asset.status not in [AssetStatus.IDLE, AssetStatus.ACTIVE]:
            raise serializers.ValidationError(
                {"asset": f"Asset must be idle or active to assign. Current status: {asset.get_status_display()}."}
            )

        return data
    
class AssetAssignmentUpdateSerializer(serializers.ModelSerializer):
    location      = serializers.PrimaryKeyRelatedField(queryset=LocationModelSnapshot.objects.all(), required=False, allow_null=True)
    project       = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), required=False, allow_null=True)
    assigned_from = serializers.DateField(required=False)

    class Meta:
        model  = AssetAssignment
        fields = ['pk','assigned_from', 'assigned_to', 'location', 'project', 'notes', 'condition']

    def validate(self, data):
        status = self.instance.status
        if status != AssetAssignmentStatus.ASSIGNED:
            raise serializers.ValidationError(
                {"status": f"Only assignments with status 'Assigned' can be updated. Current status: {self.instance.get_status_display()}."}
            )
        return data
