"""Serializers for Phase 11 construction contract administration."""

from rest_framework import serializers

from ..models import Contract, ContractMilestone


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

    class Meta:
        model = Contract
        fields = [
            'id', 'project', 'project_code', 'project_name', 'company',
            'contract_no', 'title', 'client_name', 'client_ref',
            'contract_type', 'contract_type_display', 'contract_value', 'original_value',
            'currency', 'currency_code', 'status', 'status_display',
            'start_date', 'completion_date', 'created_at',
        ]


class ContractDetailSerializer(ContractListSerializer):
    milestones = ContractMilestoneSerializer(many=True, read_only=True)

    class Meta(ContractListSerializer.Meta):
        fields = ContractListSerializer.Meta.fields + [
            'retention_pct', 'retention_cap_pct', 'mobilization_advance_pct', 'advance_recovery_pct',
            'has_escalation', 'escalation_formula', 'defect_liability_days',
            'approved_at', 'approved_by', 'updated_at', 'milestones',
        ]


class ContractWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contract
        fields = [
            'project', 'company', 'contract_no', 'title', 'client_name', 'client_ref',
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
        return attrs
