from rest_framework import serializers
from ...models import AssetAssignmentStatus, AssetRequest,AssetRequestStatus,AssetAssignment
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.utils import timezone

class AssetRequestListSerializer(serializers.ModelSerializer):
    request_type = serializers.CharField(source='get_request_type_display')
    requester = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()
    sub_category = serializers.CharField(source='sub_category.name')
    status = serializers.CharField(source='get_status_display')
    asset_assignment_status = serializers.SerializerMethodField()

    class Meta:
        model = AssetRequest
        fields = ['id', 'description','justification','request_type', 'requester', 'project', 'category','sub_category',
                  'quantity', 'required_date', 'status','asset_assignment_status', 'created_at']

    def get_requester(self, obj):
        return {
            'employee_name': obj.requester.employee_full_name,
            'employee_id': obj.requester.employee_id,
        }

    def get_project(self, obj):
        if obj.project:
            return obj.project.project_name
        return None
    
    def get_category(self,obj):
        if obj.sub_category:
            return {
                'category_id':obj.sub_category.category.id,
                'category_name':obj.sub_category.category.name
            }
        
    def get_asset_assignment_status(self,obj):
        request = AssetAssignment.objects.filter(request=obj).first()
        status = 'Pending'
        if request:
            status = request.get_status_display()
        return status


class AssetRequestDetailSerializer(serializers.ModelSerializer):
    request_type_display = serializers.CharField(source='get_request_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    duration_type_display = serializers.CharField(source='get_duration_type_display', read_only=True)
    requester = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    sub_category = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    company_information = serializers.SerializerMethodField()
    asset_assignment = serializers.SerializerMethodField()
    can_remove_assignment = serializers.SerializerMethodField()

    class Meta:
        model = AssetRequest
        fields = [
            'id', 'request_type', 'request_type_display',
            'requester', 'project', 'sub_category',
            'quantity', 'description', 'justification',
            'required_date', 'duration_type', 'duration_type_display',
            'duration_months', 'status', 'status_display',
            'signatory_details', 'signatory_history',
            'created_at', 'updated_at','company_information',
            'asset_assignment',
            'can_remove_assignment'
        ]

    def get_requester(self, obj):
        return {
            'id': obj.requester_id,
            'employee_name': obj.requester.employee_full_name,
            'employee_id': obj.requester.employee_id,
        }

    def get_project(self, obj):
        if obj.project:
            return {
                'id': obj.project_id,
                'project_name': obj.project.project_name,
            }
        return None

    def get_sub_category(self, obj):
        return {
            'id': obj.sub_category_id,
            'name': obj.sub_category.name,
            'category': {
                'id': obj.sub_category.category_id,
                'name': obj.sub_category.category.name,
            },
        }
    
    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
    
    def get_company_information(self,obj):
        return {
            'company_pk':obj.company.pk,
            'company_name':obj.company.company_name
        }
    
    def get_asset_assignment(self,obj):
        request = AssetAssignment.objects.filter(request=obj).first()
        status = 'Pending'
        if request:
            return {
                'status': request.get_status_display(),
                'assignment_id': request.pk,
                'asset_id': request.asset.id if request.asset else None,
                'asset_name': request.asset.name if request.asset else None,
                'asset_category': request.asset.category.name if request.asset and request.asset.category else None,
                'asset_sub_category': request.asset.sub_category.name if request.asset and request.asset.sub_category else None,
            }
        return {
            'status': status,
            'asset_id': None,
            'asset_name': None,
            'asset_category': None,
            'asset_sub_category': None,
            'assignment_id': None,
        }
    
    def get_can_remove_assignment(self,obj):
        assignment = AssetAssignment.objects.filter(request=obj).first()
        if assignment and assignment.status == AssetAssignmentStatus.ASSIGNED:
            return True
        return False
    
class MyAssetRequestDetailSerializer(serializers.ModelSerializer):
    request_type_display = serializers.CharField(source='get_request_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    duration_type_display = serializers.CharField(source='get_duration_type_display', read_only=True)
    requester = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    sub_category = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    company_information = serializers.SerializerMethodField()
    asset_assignment = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = AssetRequest
        fields = [
            'id', 'request_type', 'request_type_display',
            'requester', 'project', 'sub_category',
            'quantity', 'description', 'justification',
            'required_date', 'duration_type', 'duration_type_display',
            'duration_months', 'status', 'status_display',
            'signatory_details', 'signatory_history', 'can_resubmit',
            'can_submit','company_information',
            'created_at', 'updated_at',
            'asset_assignment', 'can_edit'
        ]

    def get_can_resubmit(self,obj):
        if obj.status == AssetRequestStatus.REJECTED:
            return True
        return False

    def get_can_edit(self,obj):
        if obj.status in [AssetRequestStatus.DRAFT, AssetRequestStatus.REJECTED]:
            return True
        return False
    
    def get_can_submit(self,obj):
        if obj.status == AssetRequestStatus.DRAFT:
            return True
        return False

    def get_requester(self, obj):
        return {
            'id': obj.requester_id,
            'employee_name': obj.requester.employee_full_name,
            'employee_id': obj.requester.employee_id,
        }

    def get_project(self, obj):
        if obj.project:
            return {
                'id': obj.project_id,
                'project_name': obj.project.project_name,
            }
        return None

    def get_sub_category(self, obj):
        return {
            'id': obj.sub_category_id,
            'name': obj.sub_category.name,
            'category': {
                'id': obj.sub_category.category_id,
                'name': obj.sub_category.category.name,
            },
        }
    
    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj,all_false=True)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
    
    def get_company_information(self,obj):
        return {
            'company_pk':obj.company.pk,
            'company_name':obj.company.company_name
        }
    
    def get_asset_assignment(self,obj):
        request = AssetAssignment.objects.filter(request=obj).first()
        status = 'Pending'
        if request:
            return {
                'status': request.get_status_display(),
                'assignment_id': request.pk,
                'asset_id': request.asset.id if request.asset else None,
                'asset_name': request.asset.name if request.asset else None,
                'asset_category': request.asset.category.name if request.asset and request.asset.category else None,
                'asset_sub_category': request.asset.sub_category.name if request.asset and request.asset.sub_category else None,
            }
        return {
            'status': status,
            'assignment_id': None,
            'asset_id': None,
            'asset_name': None,
            'asset_category': None,
            'asset_sub_category': None,
        }
        


class AssetRequestCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssetRequest
        fields = [
            'company','request_type', 'requester', 'project', 'sub_category',
            'quantity', 'description', 'justification',
            'required_date', 'duration_type', 'duration_months',
        ]

    def validate_description(self, value):
        if not value:
            raise serializers.ValidationError("Description is required")
        return value
    
    def validate_justification(self,value):
        if not value:
            raise serializers.ValidationError("Justification is required")
        return value
    
    def validate_required_date(self,value):
        if not value:
            raise serializers.ValidationError("Date is required")
        
        today = timezone.localdate()

        if value < today:
            raise serializers.ValidationError("Required date cannot be in the past")
        return value

    def validate(self, attrs):
        if attrs.get('request_type') == AssetRequest.REQUEST_PROJECT and not attrs.get('project'):
            raise serializers.ValidationError(
                {'project': 'Project is required for project-type requests.'}
            )
        if attrs.get('duration_type') == AssetRequest.DURATION_TEMPORARY and not attrs.get('duration_months'):
            raise serializers.ValidationError(
                {'duration_months': 'Duration months is required for temporary requests.'}
            )
        return attrs

    def create(self, validated_data):
        return super().create(validated_data)


class AssetRequestUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = AssetRequest
        fields = [
            'request_type', 'project',
            'quantity', 'description', 'justification',
            'required_date', 'duration_type', 'duration_months',
        ]

    def validate_description(self, value):
        if not value:
            raise serializers.ValidationError("Description is required")
        return value
    
    def validate_justification(self,value):
        if not value:
            raise serializers.ValidationError("Justification is required")
        return value
    
    def validate_required_date(self,value):
        if not value:
            raise serializers.ValidationError("Date is required")
        return value

    def validate(self, attrs):
        instance = self.instance
        request_type = attrs.get('request_type', instance.request_type)
        project = attrs.get('project', instance.project)
        duration_type = attrs.get('duration_type', instance.duration_type)
        duration_months = attrs.get('duration_months', instance.duration_months)

        if attrs.get("sub_category"):
            raise serializers.ValidationError("Cannot Change Sub Category.")

        if request_type == AssetRequest.REQUEST_PROJECT and not project:
            raise serializers.ValidationError(
                {'project': 'Project is required for project-type requests.'}
            )
        if duration_type == AssetRequest.DURATION_TEMPORARY and not duration_months:
            raise serializers.ValidationError(
                {'duration_months': 'Duration months is required for temporary requests.'}
            )
        
        if instance.status not in [AssetRequestStatus.DRAFT,AssetRequestStatus.REJECTED]:
            raise serializers.ValidationError({'error':'Cannot edit now as not in draft or rejected status'})
        
        return attrs