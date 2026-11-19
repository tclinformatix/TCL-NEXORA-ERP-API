from rest_framework import serializers

from accounting.receipt_management.models import Receipt, ReceiptAllocation


class ReceiptAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReceiptAllocation
        fields = ['id', 'target_content_type', 'target_object_id', 'reference', 'allocated_amount']


def _payer_display(obj):
    """Who paid: the tagged customer/employee entity when there is one, else the free-text name."""
    if obj.payer_subsidiary_entity_id:
        entity = obj.payer_subsidiary_entity
        return entity.display_name or entity.code or obj.payer_name
    if obj.payer_employee_id:
        return obj.payer_employee.employee_full_name
    return obj.payer_name


class ReceiptListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    receipt_type_display = serializers.CharField(source='get_receipt_type_display', read_only=True)
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)
    payer_display = serializers.SerializerMethodField()

    def get_payer_display(self, obj):
        return _payer_display(obj)

    class Meta:
        model = Receipt
        fields = [
            'id', 'receipt_no', 'receipt_type', 'receipt_type_display', 'payer_name', 'payer_display',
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
    payer_display = serializers.SerializerMethodField()
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)
    bank_account_name = serializers.SerializerMethodField()
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)
    ar_account_name = serializers.SerializerMethodField()
    # Dynamic signatory approval chain (the frontend SignatoryCard); empty without a request or a chain.
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    # True when the caller submitted this receipt: maker-checker refuses their approval, so the UI hides it.
    is_submitter = serializers.SerializerMethodField()

    class Meta:
        model = Receipt
        fields = [
            'id', 'receipt_no', 'company', 'receipt_type',
            'payer_employee', 'payer_employee_name', 'payer_subsidiary_entity',
            'payer_name', 'payer_display', 'bank_account', 'bank_account_number', 'bank_account_name', 'ar_account',
            'ar_account_name', 'cost_center_name', 'receipt_method', 'incoming_cheque',
            'amount', 'currency', 'fx_rate', 'receipt_date', 'cost_center', 'narration',
            'status', 'bank_transaction', 'journal_entry', 'created_by', 'submitted_by',
            'approved_by', 'rejection_reason', 'created_at', 'posted_at',
            'allocations', 'allocated_total', 'unapplied_amount', 'status_history',
            'signatory_details', 'signatory_history', 'is_submitter',
        ]

    def get_is_submitter(self, obj):
        from accounting.bank_management.utils.request_context import get_acting_employee
        request = self.context.get('request')
        if not request or not obj.submitted_by_id:
            return False
        employee = get_acting_employee(request)
        return bool(employee and str(employee.pk) == str(obj.submitted_by_id))

    def get_signatory_details(self, obj):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request, obj) if request else {}

    def get_signatory_history(self, obj):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request, obj) if request else {}

    def get_payer_display(self, obj):
        return _payer_display(obj)

    def get_bank_account_name(self, obj):
        bank = obj.bank_account
        return bank.account_name or bank.bank.name

    def get_ar_account_name(self, obj):
        return f'{obj.ar_account.code} — {obj.ar_account.name}' if obj.ar_account_id else None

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
