from rest_framework import serializers

from accounting.cheque_management.models import (
    ChequeBook, ChequeLeaf, Cheque, ChequeStatusHistory, DepositSlip, DepositSlipItem,
    ChequePrintTemplate, ChequePrintLog,
)


class ChequeLeafSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChequeLeaf
        fields = ['id', 'cheque_book', 'cheque_page_number', 'numeric_number', 'status', 'used_at']


class ChequeBookSerializer(serializers.ModelSerializer):
    leaf_count = serializers.SerializerMethodField()
    available_count = serializers.SerializerMethodField()

    class Meta:
        model = ChequeBook
        fields = [
            'id', 'bank_account', 'cheque_book_no', 'cheque_book_name', 'prefix',
            'first_page_number', 'last_page_number', 'total_pages', 'description',
            'status', 'created_at', 'leaf_count', 'available_count',
        ]
        read_only_fields = ['id', 'total_pages', 'created_at']

    def get_leaf_count(self, obj):
        return obj.leaves.count()

    def get_available_count(self, obj):
        return obj.leaves.filter(status='AVAILABLE').count()


class ChequeListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    direction_display = serializers.CharField(source='get_direction_display', read_only=True)
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)
    account_name = serializers.CharField(source='bank_account.account_name',read_only=True)
    bank_name = serializers.CharField(source='bank_account.bank.name',read_only=True)
    branch_name = serializers.CharField(source='bank_account.branch.branch_name',read_only=True)

    class Meta:
        model = Cheque
        fields = [
            'id', 'cheque_number', 'direction', 'direction_display', 'bank_account',
            'bank_account_number','account_name','bank_name','branch_name', 'amount', 'cheque_date', 'payee_name', 'drawer_name',
            'status', 'status_display', 'is_post_dated', 'print_count', 'created_at',
        ]


class ChequeDetailSerializer(serializers.ModelSerializer):
    status_history = serializers.SerializerMethodField()
    cost_allocations = serializers.SerializerMethodField()

    class Meta:
        model = Cheque
        fields = [
            'id', 'company', 'direction', 'project', 'cost_center', 'account',
            'subsidiary_entity', 'journal_type', 'bank_account', 'cheque_book', 'cheque_leaf',
            'cheque_number', 'amount', 'cheque_date', 'received_or_issued_date', 'clearing_date',
            'payee_name', 'drawer_name', 'status', 'is_post_dated', 'presented_date',
            'deposited_date', 'cleared_date', 'bounced_date', 'bounce_reason', 'bounce_note',
            'bank_reference', 'remarks', 'posted_journal_id', 'clearing_journal_entry',
            'bounce_fee_txn', 'posted_at', 'print_count', 'created_at', 'status_history',
            'cost_allocations',
        ]

    def get_cost_allocations(self, obj):
        """How a cheque covering several cost centres (a consolidated payroll cheque) splits
        over them. Empty for an ordinary cheque, which is wholly its ``cost_center``."""
        return [
            {'cost_center': str(a.cost_center_id), 'cost_center_name': a.cost_center.cost_center_name,
             'project': str(a.project_id) if a.project_id else None,
             'amount': str(a.amount), 'headcount': a.headcount}
            for a in obj.cost_allocations.select_related('cost_center').order_by('pk')
        ]

    def get_status_history(self, obj):
        return [
            {'from_status': h.from_status, 'to_status': h.to_status,
             'action_note': h.action_note, 'acted_at': h.acted_at, 'acted_by_name': h.acted_by_name}
            for h in obj.history.all().order_by('acted_at')
        ]


class DepositSlipSerializer(serializers.ModelSerializer):
    cheques = serializers.SerializerMethodField()

    class Meta:
        model = DepositSlip
        fields = ['id', 'company', 'bank_account_id', 'slip_number', 'deposit_date',
                  'remarks', 'created_at', 'posted_journal_id', 'cheques']
        read_only_fields = ['id', 'created_at']

    def get_cheques(self, obj):
        return [str(item.cheque_id) for item in obj.items.all()]


class ChequePrintTemplateSerializer(serializers.ModelSerializer):
    bank_name = serializers.CharField(source='bank.name', read_only=True, default=None)

    class Meta:
        model = ChequePrintTemplate
        fields = [
            'id', 'company', 'bank', 'bank_name', 'name', 'page_width_mm', 'page_height_mm',
            'calibration_offset_x', 'calibration_offset_y', 'fields', 'crossing_text',
            'is_default', 'is_active', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']
        extra_kwargs = {'company': {'required': False}}


class ChequePrintLogSerializer(serializers.ModelSerializer):
    template_name = serializers.CharField(source='template.name', read_only=True, default=None)

    class Meta:
        model = ChequePrintLog
        fields = [
            'id', 'cheque', 'template', 'template_name', 'printed_at', 'printed_by_name',
            'is_reprint', 'reason', 'calibration_used',
        ]
