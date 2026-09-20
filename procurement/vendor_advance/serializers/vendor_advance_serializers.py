from rest_framework import serializers

from procurement.vendor_advance.models import (
    VendorAdvance, VendorAdjustment, VendorAdjustmentLine,
)


class VendorAdvanceSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)
    source_display = serializers.CharField(source='get_source_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)
    project_name = serializers.CharField(source='project.project_name', read_only=True, default=None)
    currency_code = serializers.CharField(source='currency.code', read_only=True, default=None)
    source_payment_no = serializers.CharField(source='source_payment.payment_no', read_only=True, default=None)
    source_bill_no = serializers.CharField(source='source_bill.bill_no', read_only=True, default=None)
    balance = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = VendorAdvance
        fields = [
            'id', 'advance_no', 'company', 'supplier', 'supplier_name',
            'kind', 'kind_display', 'source', 'source_display',
            'source_payment', 'source_payment_no', 'source_bill', 'source_bill_no',
            'purchase_order', 'po_no', 'project', 'project_name', 'cost_center',
            'currency', 'currency_code', 'fx_rate', 'advance_date',
            'amount', 'ait_withheld', 'ait_released', 'adjusted_amount', 'refunded_amount', 'balance',
            'status', 'status_display', 'over_cap_reason', 'remarks', 'created_at',
        ]


class VendorAdjustmentLineSerializer(serializers.ModelSerializer):
    advance_no = serializers.CharField(source='advance.advance_no', read_only=True)
    advance_kind = serializers.CharField(source='advance.kind', read_only=True)
    bill_no = serializers.CharField(source='vendor_bill.bill_no', read_only=True)
    supplier_invoice_no = serializers.CharField(source='vendor_bill.supplier_invoice_no', read_only=True)
    po_no = serializers.CharField(source='vendor_bill.purchase_order.po_no', read_only=True, default=None)

    class Meta:
        model = VendorAdjustmentLine
        fields = ['id', 'sequence', 'advance', 'advance_no', 'advance_kind', 'vendor_bill', 'bill_no',
                  'supplier_invoice_no', 'po_no', 'amount', 'ait_released', 'ap_settled', 'cost_center']


class VendorAdjustmentListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = VendorAdjustment
        fields = ['id', 'adjustment_no', 'company', 'supplier', 'supplier_name', 'adjustment_date',
                  'status', 'status_display', 'total_amount', 'is_system_suggested', 'created_at']


class VendorAdjustmentDetailSerializer(VendorAdjustmentListSerializer):
    lines = VendorAdjustmentLineSerializer(many=True, read_only=True)
    status_history = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    journal_entry_no = serializers.SerializerMethodField()

    class Meta(VendorAdjustmentListSerializer.Meta):
        fields = VendorAdjustmentListSerializer.Meta.fields + [
            'narration', 'suggested_for_bill', 'journal_entry', 'journal_entry_no', 'reversal_entry',
            'created_by', 'submitted_by', 'approved_by', 'rejection_reason', 'posted_at', 'reversed_at',
            'lines', 'status_history', 'signatory_details', 'signatory_history',
        ]

    def get_journal_entry_no(self, obj):
        entry = obj.journal_entry
        return getattr(entry, 'doc_no', None) if entry else None

    def get_status_history(self, obj):
        return [{'from_status': h.from_status, 'to_status': h.to_status, 'action_note': h.action_note,
                 'acted_at': h.acted_at} for h in obj.status_history.all()]

    def get_signatory_details(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        return ERPSignatoryApprovalUtils.get_signatory_details(request, obj)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        return ERPSignatoryApprovalUtils.get_signatory_history(request, obj)
