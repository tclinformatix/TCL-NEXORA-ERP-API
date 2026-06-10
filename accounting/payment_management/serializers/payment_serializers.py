from rest_framework import serializers

from accounting.payment_management.models import (
    Payment, PaymentAllocation, PaymentBatch,
)


class PaymentAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAllocation
        fields = ['id', 'purchase_payable', 'target_content_type', 'target_object_id', 'allocated_amount']


class PaymentListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    payment_type_display = serializers.CharField(source='get_payment_type_display', read_only=True)
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'payment_no', 'payment_type', 'payment_type_display', 'payee_name',
            'supplier', 'bank_account', 'bank_account_number', 'amount', 'currency',
            'payment_method', 'payment_date', 'status', 'status_display', 'created_at',
        ]


class PaymentDetailSerializer(serializers.ModelSerializer):
    allocations = PaymentAllocationSerializer(many=True, read_only=True)
    allocated_total = serializers.SerializerMethodField()
    status_history = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            'id', 'payment_no', 'company', 'payment_type', 'supplier',
            'payee_subsidiary_entity', 'payee_name', 'bank_account', 'ap_account',
            'payment_method', 'cheque', 'amount', 'currency', 'fx_rate',
            'withheld_ait', 'ait_account', 'payment_date', 'cost_center', 'narration',
            'status', 'bank_transaction', 'journal_entry', 'created_by', 'submitted_by',
            'approved_by', 'rejection_reason', 'created_at', 'posted_at',
            'allocations', 'allocated_total', 'status_history',
        ]

    def get_allocated_total(self, obj):
        return str(obj.allocated_total)

    def get_status_history(self, obj):
        return [
            {'from_status': h.from_status, 'to_status': h.to_status,
             'action_note': h.action_note, 'acted_at': h.acted_at}
            for h in obj.status_history.all()
        ]


class PaymentBatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentBatch
        fields = ['id', 'batch_no', 'company', 'bank_account', 'status', 'total_amount', 'created_at']
        read_only_fields = ['id', 'batch_no', 'total_amount', 'created_at']
