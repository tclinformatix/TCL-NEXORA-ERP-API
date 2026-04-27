from rest_framework import serializers
from ...models import AssetRequest,AssetRequestStatus,AssetRequestCommentsHistory
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from .asset_request_comment_history_serializer import AssetRequestCommentsHistoryDetailsSerializer


class AssetRequestListSerializer(serializers.ModelSerializer):
    request_type = serializers.CharField(source='get_request_type_display')
    requester = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()
    sub_category = serializers.CharField(source='sub_category.name')
    status = serializers.CharField(source='get_status_display')

    class Meta:
        model = AssetRequest
        fields = ['id', 'description','justification','request_type', 'requester', 'project', 'category','sub_category',
                  'quantity', 'required_date', 'status', 'created_at']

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


class AssetRequestDetailSerializer(serializers.ModelSerializer):
    request_type_display = serializers.CharField(source='get_request_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    duration_type_display = serializers.CharField(source='get_duration_type_display', read_only=True)
    requester = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    sub_category = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    modification_request_comments = serializers.SerializerMethodField()

    class Meta:
        model = AssetRequest
        fields = [
            'id', 'request_type', 'request_type_display',
            'requester', 'project', 'sub_category',
            'quantity', 'description', 'justification',
            'required_date', 'duration_type', 'duration_type_display',
            'duration_months', 'status', 'status_display',
            'signatory_details','can_resubmit','modification_request_comments',
            'created_at', 'updated_at',
        ]

    def get_can_resubmit(self,obj):
        if obj.status == AssetRequestStatus.MODIFICATION_REQUIRED:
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
    
    def get_modification_request_comments(self,obj):
        comments = AssetRequestCommentsHistory.objects.filter(asset_request=obj).order_by('-created_at')
        return AssetRequestCommentsHistoryDetailsSerializer(comments,many=True).data
    
    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)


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
            'request_type', 'project', 'sub_category',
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

        if request_type == AssetRequest.REQUEST_PROJECT and not project:
            raise serializers.ValidationError(
                {'project': 'Project is required for project-type requests.'}
            )
        if duration_type == AssetRequest.DURATION_TEMPORARY and not duration_months:
            raise serializers.ValidationError(
                {'duration_months': 'Duration months is required for temporary requests.'}
            )
        return attrs

    def validate_request_type(self, value):
        if self.instance and self.instance.status not in [AssetRequestStatus.DRAFT,AssetRequestStatus.MODIFICATION_REQUIRED] :
            raise serializers.ValidationError(
                'Request type can only be changed while the request is in Draft status.'
            )
        return value