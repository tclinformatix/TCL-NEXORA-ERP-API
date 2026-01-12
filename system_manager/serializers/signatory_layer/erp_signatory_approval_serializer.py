from rest_framework import serializers
from ...signatory_layer.models import ERPSignatoryApproval


class ERPSignatoryApprovalListSerializer(serializers.ModelSerializer):
    layer_name = serializers.CharField(source='layer.name', read_only=True, allow_null=True)
    layer_number = serializers.IntegerField(source='layer.layer_number', read_only=True, allow_null=True)
    action_by_name = serializers.CharField(source='action_by.employee_full_name', read_only=True, allow_null=True)
    approvers_count = serializers.IntegerField(source='role_approvers.count', read_only=True)
    task_content_type_name = serializers.CharField(source='task_content_type.model', read_only=True)
    
    class Meta:
        model = ERPSignatoryApproval
        fields = [
            'id', 'task_content_type', 'task_content_type_name', 'task_object_id',
            'layer', 'layer_name', 'layer_number', 'role_type', 'sequence',
            'status', 'action_by', 'action_by_name', 'action_at',
            'approvers_count', 'created_at'
        ]


class ERPSignatoryApprovalDetailsSerializer(serializers.ModelSerializer):
    layer_name = serializers.CharField(source='layer.name', read_only=True, allow_null=True)
    layer_number = serializers.IntegerField(source='layer.layer_number', read_only=True, allow_null=True)
    engine_name = serializers.CharField(source='layer.engine.name', read_only=True, allow_null=True)
    action_by_name = serializers.CharField(source='action_by.employee_full_name', read_only=True, allow_null=True)
    task_content_type_name = serializers.CharField(source='task_content_type.model', read_only=True)
    role_approvers = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    
    class Meta:
        model = ERPSignatoryApproval
        fields = [
            'id', 'task_content_type', 'task_content_type_name', 'task_object_id',
            'layer', 'layer_name', 'layer_number', 'engine_name',
            'role_type', 'sequence', 'status', 'comments',
            'action_by', 'action_by_name', 'action_at',
            'role_approvers', 'meta_data', 'created_at', 'updated_at',
            'history'
        ]
    
    def get_role_approvers(self, obj):
        return [{
            'id': emp.pk,
            'employee_id': emp.employee_id,
            'employee_full_name': emp.employee_full_name,
        } for emp in obj.role_approvers.all()]
    
    def get_history(self,obj):
        ct = obj.task_content_type
        model_class = ct.model_class()
        history = {}
        all_task_history = model_class.objects.select_related('layer','role_approvers','action_by').filter(task=obj.task).order_by('-sequence')
        for approver in all_task_history:
            history[approver.sequence] = {
                'status':approver.status,
                'role_type':approver.role_type
            }
        return history
