from rest_framework import serializers

from accounting.receipt_management.models import Receipt, ReceiptAllocation


class ReceiptAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReceiptAllocation
        fields = ['id', 'target_content_type', 'target_object_id', 'reference', 'allocated_amount']


class ReceiptListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    receipt_type_display = serializers.CharField(source='get_receipt_type_display', read_only=True)
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)

    class Meta:
        model = Receipt
        fields = [
            'id', 'receipt_no', 'receipt_type', 'receipt_type_display', 'payer_name',
            'bank_account', 'bank_account_number', 'amount', 'currency', 'receipt_method',
            'receipt_date', 'status', 'status_display', 'created_at',
        ]


class ReceiptDetailSerializer(serializers.ModelSerializer):
    allocations = ReceiptAllocationSerializer(many=True, read_only=True)
    allocated_total = serializers.SerializerMethodField()
    unapplied_amount = serializers.SerializerMethodField()
    status_history = serializers.SerializerMethodField()
    payer_employee_name = serializers.CharField(
        source='payer_employee.employee_full_name', read_only=True, default=None,
    )

    class Meta:
        model = Receipt
        fields = [
            'id', 'receipt_no', 'company', 'receipt_type',
            'payer_employee', 'payer_employee_name', 'payer_subsidiary_entity',
            'payer_name', 'bank_account', 'ar_account', 'receipt_method', 'incoming_cheque',
            'amount', 'currency', 'fx_rate', 'receipt_date', 'cost_center', 'narration',
            'status', 'bank_transaction', 'journal_entry', 'created_by', 'submitted_by',
            'approved_by', 'rejection_reason', 'created_at', 'posted_at',
            'allocations', 'allocated_total', 'unapplied_amount', 'status_history',
        ]

    def get_allocated_total(self, obj):
        return str(obj.allocated_total)

    def get_unapplied_amount(self, obj):
        return str(obj.unapplied_amount)

    def get_status_history(self, obj):
        return [
            {'from_status': h.from_status, 'to_status': h.to_status,
             'action_note': h.action_note, 'acted_at': h.acted_at}
            for h in obj.status_history.all()
        ]
