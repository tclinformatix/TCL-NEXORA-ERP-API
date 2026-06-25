"""Serializers for Phase 11 contract finance (retention, advance, escalation)."""

from rest_framework import serializers

from ..models import RetentionLedger, AdvancePayment, AdvanceRecoverySchedule, PriceEscalation


class RetentionLedgerSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)

    class Meta:
        model = RetentionLedger
        fields = [
            'id', 'contract', 'contract_no', 'bill_type', 'bill_ref',
            'held_amount', 'released_amount', 'balance', 'release_trigger', 'released_at', 'created_at',
        ]


class AdvanceRecoveryScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdvanceRecoverySchedule
        fields = ['id', 'advance', 'bill_type', 'bill_ref', 'recovery_amount', 'recovered_at', 'created_at']


class AdvancePaymentSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)
    advance_type_display = serializers.CharField(source='get_advance_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    recoveries = AdvanceRecoveryScheduleSerializer(many=True, read_only=True)

    class Meta:
        model = AdvancePayment
        fields = [
            'id', 'contract', 'contract_no', 'advance_type', 'advance_type_display',
            'advance_amount', 'paid_date', 'recovery_pct', 'balance',
            'status', 'status_display', 'recoveries', 'created_at', 'updated_at',
        ]
        read_only_fields = ['balance', 'status']


class AdvancePaymentWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdvancePayment
        fields = ['contract', 'advance_type', 'advance_amount', 'paid_date', 'recovery_pct']

    def validate_advance_amount(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError("Advance amount cannot be negative.")
        return value


class PriceEscalationSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)

    class Meta:
        model = PriceEscalation
        fields = [
            'id', 'contract', 'contract_no', 'period_from', 'period_to',
            'base_indices', 'current_indices', 'escalation_factor',
            'applicable_value', 'escalation_amount', 'created_at',
        ]
