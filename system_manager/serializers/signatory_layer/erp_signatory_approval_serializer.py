from rest_framework import serializers
from ...signatory_layer.models import ERPSignatoryApproval


class ERPSignatoryApprovalListSerializer(serializers.ModelSerializer):
    layer_name = serializers.CharField(source='layer.name', read_only=True, allow_null=True)
    action_by_name = serializers.CharField(source='action_by.employee_full_name', read_only=True, allow_null=True)
    approvers_count = serializers.IntegerField(source='role_approvers.count', read_only=True)
    task_content_type_name = serializers.CharField(source='task_content_type.model', read_only=True)
    content_type_list_details = serializers.SerializerMethodField()
    
    class Meta:
        model = ERPSignatoryApproval
        fields = [
            'id', 'task_content_type', 'task_content_type_name', 'task_object_id',
            'layer', 'layer_name', 'role_type', 'sequence',
            'status', 'action_by', 'action_by_name', 'action_at',
            'content_type_list_details',
            'approvers_count', 'created_at'
        ]
    
    def get_content_type_list_details(self,obj):
        from ...signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        return ERPSignatoryApprovalUtils.get_content_type_list_details(obj.task_content_type,obj.task_object_id)
    


class ERPSignatoryApprovalDetailsSerializer(serializers.ModelSerializer):
    layer_name = serializers.CharField(source='layer.name', read_only=True, allow_null=True)
    engine_name = serializers.CharField(source='layer.engine.name', read_only=True, allow_null=True)
    action_by_name = serializers.CharField(source='action_by.employee_full_name', read_only=True, allow_null=True)
    task_content_type_name = serializers.CharField(source='task_content_type.model', read_only=True)
    role_approvers = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    content_type_details = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = ERPSignatoryApproval
        fields = [
            'id', 'task_content_type', 'task_content_type_name', 'task_object_id',
            'layer', 'layer_name', 'engine_name',
            'role_type', 'sequence', 'status', 'comments',
            'action_by', 'action_by_name', 'action_at',
            'signatory_details', 'signatory_history', 'role_approvers', 'meta_data', 'created_at', 'updated_at',
            'history','content_type_details'
        ]

    def get_content_type_details(self,obj):
        from ...signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_content_type_details(request,obj.task_content_type,obj.task_object_id)
    
    def get_role_approvers(self, obj):
        return [{
            'id': emp.pk,
            'employee_id': emp.employee_id,
            'employee_full_name': emp.employee_full_name,
            'role_type':obj.role_type
        } for emp in obj.role_approvers.all()]
    
    def get_history(self,obj):
        # ct = obj.task_content_type
        # model_class = ct.model_class()
        sequence_history = {}
        all_task_history = ERPSignatoryApproval.objects.select_related('layer','action_by').prefetch_related('role_approvers').filter(task_content_type=obj.task_content_type,task_object_id=obj.task_object_id).order_by('sequence')
        for approver in all_task_history:
            history = {}
            history[f"{approver.role_approvers.first().employee_full_name}"] = {
                'status':approver.status,
                'role_type':approver.role_type,
                'comments':approver.comments,
                'meta_data':approver.meta_data,
            }
        
            if f"Sequence {approver.sequence}" in sequence_history:
                sequence_history[f"Sequence {approver.sequence}"].append(history)
            else:
                sequence_history[f"Sequence {approver.sequence}"] = []
                sequence_history[f"Sequence {approver.sequence}"].append(history)
            
        return sequence_history
    
    def get_signatory_details(self,obj):
        from ...signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        from ...signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
