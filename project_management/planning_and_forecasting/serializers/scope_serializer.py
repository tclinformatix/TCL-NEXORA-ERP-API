from rest_framework import serializers

from ..models import ScopeBaseline, Deliverable, ScopeItem, ScopeChangeRequest, ScopeChangeLine
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

# ----------------- Deliverable -----------------
class DeliverableSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)

    class Meta:
        model = Deliverable
        fields = [
            'id', 'scope_baseline', 'project', 'name', 'code', 'description',
            'acceptance_criteria', 'deliverable_type', 'due_date', 'owner', 'owner_name',
            'status', 'sort_order', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'project', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


# ----------------- Scope Item -----------------
class ScopeItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScopeItem
        fields = [
            'id', 'scope_baseline', 'deliverable', 'parent_item', 'code', 'name',
            'description', 'inclusion', 'project_work', 'estimated_effort_hours',
            'sort_order', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


# ----------------- Scope Baseline -----------------
class ScopeBaselineListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    deliverable_count = serializers.SerializerMethodField()
    scope_item_count = serializers.SerializerMethodField()

    class Meta:
        model = ScopeBaseline
        fields = [
            'id', 'project', 'project_name', 'version_no', 'title', 'status',
            'is_current', 'deliverable_count', 'scope_item_count', 'created_at',
        ]

    def get_deliverable_count(self, obj):
        return obj.deliverables.count()

    def get_scope_item_count(self, obj):
        return obj.scope_items.count()


class ScopeBaselineDetailSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    deliverables = DeliverableSerializer(many=True, read_only=True)
    scope_items = ScopeItemSerializer(many=True, read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_freeze = serializers.SerializerMethodField()
    can_set_current = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = ScopeBaseline
        fields = [
            'id', 'project', 'project_name', 'version_no', 'title', 'status',
            'is_current', 'parent_version', 'frozen_at', 'frozen_by',
            'approved_at', 'approved_by', 'created_by', 'created_by_name',
            'deliverables', 'scope_items', 'created_at', 'updated_at',
            'can_submit','can_freeze','can_set_current',
            'signatory_details', 'signatory_history',
        ]

    def get_can_set_current(self, obj):
        if obj.status not in ['approved','frozen']:
            return False
        return True

    def get_can_freeze(self, obj):
        if obj.status != 'approved':
            return False
        return True
    
    def get_can_submit(self, obj):
        if obj.status != 'draft':
            return False
        return True

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class ScopeBaselineCreateSerializer(serializers.ModelSerializer):
    # version_no is assigned by the service (max+1 per project); excluded here so
    # DRF does not auto-add a UniqueTogetherValidator that would use the model default.
    class Meta:
        model = ScopeBaseline
        fields = ['id', 'project', 'title', 'parent_version', 'created_by']
        read_only_fields = ['id']


class ScopeBaselineUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScopeBaseline
        fields = ['title']


# ----------------- Change Request -----------------
class ScopeChangeLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScopeChangeLine
        fields = ['id', 'change_request', 'action', 'target_scope_item', 'proposed_payload', 'applied', 'created_at']
        read_only_fields = ['id', 'applied', 'created_at']


class ScopeChangeRequestListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = ScopeChangeRequest
        fields = [
            'id', 'project', 'project_name', 'scope_baseline', 'cr_number', 'title',
            'change_type', 'status', 'impact_schedule_days', 'impact_cost', 'created_at',
        ]


class ScopeChangeRequestDetailSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    requested_by_name = serializers.CharField(source='requested_by.employee_full_name', read_only=True)
    lines = ScopeChangeLineSerializer(many=True, read_only=True)

    class Meta:
        model = ScopeChangeRequest
        fields = [
            'id', 'project', 'project_name', 'scope_baseline', 'cr_number', 'title',
            'description', 'justification', 'change_type', 'impact_scope',
            'impact_schedule_days', 'impact_cost', 'status', 'requested_by',
            'requested_by_name', 'decided_at', 'decided_by', 'resulting_baseline',
            'lines', 'created_at', 'updated_at',
        ]


class ScopeChangeRequestCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScopeChangeRequest
        fields = [
            'id', 'project', 'scope_baseline', 'title', 'description', 'justification',
            'change_type', 'impact_scope', 'impact_schedule_days', 'impact_cost', 'requested_by',
        ]
        read_only_fields = ['id']


class ScopeChangeRequestUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScopeChangeRequest
        fields = [
            'title', 'description', 'justification', 'change_type',
            'impact_scope', 'impact_schedule_days', 'impact_cost',
        ]
