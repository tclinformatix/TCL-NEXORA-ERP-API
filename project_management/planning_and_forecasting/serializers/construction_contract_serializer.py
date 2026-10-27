"""Serializers for Phase 11 construction contract administration."""
from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from ..models import Contract, ContractMilestone, VariationOrder, VariationOrderLine


class ContractMilestoneSerializer(serializers.ModelSerializer):
    trigger_display = serializers.CharField(source='get_trigger_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = ContractMilestone
        fields = [
            'id', 'contract', 'milestone', 'name', 'milestone_value',
            'trigger', 'trigger_display', 'target_pct', 'target_date',
            'status', 'status_display', 'created_at', 'updated_at',
        ]
        read_only_fields = ['contract', 'created_at', 'updated_at']


class ContractMilestoneWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContractMilestone
        fields = ['milestone', 'name', 'milestone_value', 'trigger', 'target_pct', 'target_date', 'status']


class ContractListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    project_name = serializers.CharField(source='project.project_name', read_only=True, default=None)
    contract_type_display = serializers.CharField(source='get_contract_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True, default=None)
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True, default=None)

    class Meta:
        model = Contract
        fields = [
            'id', 'project', 'project_code', 'project_name', 'company',
            'contract_no', 'title', 'client_name', 'client_ref', 'customer', 'customer_name',
            'contract_type', 'contract_type_display', 'contract_value', 'original_value',
            'currency', 'currency_code', 'status', 'status_display',
            'start_date', 'completion_date','created_at',
        ]


class ContractDetailSerializer(ContractListSerializer):
    milestones = ContractMilestoneSerializer(many=True, read_only=True)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(ContractListSerializer.Meta):
        fields = ContractListSerializer.Meta.fields + [
            'retention_pct', 'retention_cap_pct', 'mobilization_advance_pct', 'advance_recovery_pct',
            'has_escalation', 'escalation_formula', 'defect_liability_days',
            'approved_at', 'approved_by', 'updated_at', 'milestones',
            'signatory_details',
            'can_submit','signatory_history',
        ]

    def get_can_submit(self,obj):
        if obj.status in ('draft','rejected'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class ContractWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contract
        fields = [
            'project', 'company', 'contract_no', 'title', 'client_name', 'client_ref', 'customer',
            'contract_type', 'contract_value', 'currency', 'cost_center',
            'retention_pct', 'retention_cap_pct', 'mobilization_advance_pct', 'advance_recovery_pct',
            'has_escalation', 'escalation_formula', 'defect_liability_days',
            'start_date', 'completion_date',
        ]

    def validate(self, attrs):
        # Percentage sanity (avoid the "incorrect figures" pitfall).
        for field in ('retention_pct', 'retention_cap_pct', 'mobilization_advance_pct', 'advance_recovery_pct'):
            value = attrs.get(field)
            if value is not None and (value < 0 or value > 100):
                raise serializers.ValidationError({field: "Percentage must be between 0 and 100."})
        value = attrs.get('contract_value')
        if value is not None and value < 0:
            raise serializers.ValidationError({'contract_value': "Contract value cannot be negative."})
        customer = attrs.get('customer')
        if customer is not None:
            company = attrs.get('company') or getattr(self.instance, 'company', None)
            if company is not None and customer.company_id != company.pk:
                raise serializers.ValidationError({'customer': "The customer belongs to another company."})
            if not (attrs.get('client_name') or getattr(self.instance, 'client_name', None)):
                attrs['client_name'] = customer.customer_name
        return attrs


class VariationOrderLineSerializer(serializers.ModelSerializer):
    action_display = serializers.CharField(source='get_action_display', read_only=True)
    boq_code = serializers.CharField(source='boq_line.code', read_only=True, default=None)

    class Meta:
        model = VariationOrderLine
        fields = [
            'id', 'variation_order', 'action', 'action_display', 'boq_line', 'boq_code',
            'new_item_payload', 'quantity', 'rate', 'amount', 'applied', 'created_at',
        ]
        read_only_fields = ['variation_order', 'applied', 'created_at']


class VariationOrderLineWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = VariationOrderLine
        fields = ['action', 'boq_line', 'new_item_payload', 'quantity', 'rate', 'amount']


class VariationOrderListSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    vo_type_display = serializers.CharField(source='get_vo_type_display', read_only=True)

    class Meta:
        model = VariationOrder
        fields = [
            'id', 'company', 'contract', 'contract_no', 'project', 'vo_no', 'title',
            'vo_type', 'vo_type_display', 'contract_value_impact', 'time_impact_days',
            'status', 'status_display', 'created_at',
        ]


class VariationOrderDetailSerializer(VariationOrderListSerializer):
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(VariationOrderListSerializer.Meta):
        fields = VariationOrderListSerializer.Meta.fields + [
            'description', 'justification', 'scope_change_request', 'revised_contract_value',
            'requested_by', 'decided_at', 'decided_by', 'updated_at',
            'can_submit','signatory_details','signatory_history'
        ]

    def get_can_submit(self,obj):
        if obj.status in ('draft','rejected'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)

class VariationOrderWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = VariationOrder
        fields = [
            'contract', 'company', 'project', 'scope_change_request', 'vo_no', 'title',
            'description', 'justification', 'vo_type', 'contract_value_impact', 'time_impact_days',
        ]
