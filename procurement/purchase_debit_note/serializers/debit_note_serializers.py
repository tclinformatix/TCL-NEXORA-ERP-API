from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from procurement.purchase_debit_note.models import (
    ProcurementDebitNote, ProcurementDebitNoteLineItem,
    DebitNoteStatus
)


class DebitNoteLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)

    class Meta:
        model = ProcurementDebitNoteLineItem
        fields = [
            'id', 'line_no', 'qc_line', 'grn_line',
            'item', 'item_name', 'item_sku',
            'quantity', 'unit_cost', 'gross_amount', 'tax_amount', 'line_total',
            # How posting split the claim: GR-IR (unbilled) / supplier AP (billed) / VAT / AIT / loss
            'clearing_amount_base', 'ap_amount_base', 'vat_amount_base', 'ait_amount_base',
            'variance_amount_base', 'bill_credits',
        ]


class DebitNoteListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    reason_type_display = serializers.CharField(source='get_reason_type_display', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True, default=None)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    qc_no = serializers.CharField(source='qc_inspection.qc_no', read_only=True, default=None)

    class Meta:
        model = ProcurementDebitNote
        fields = [
            'id', 'debit_note_no', 'status', 'status_display',
            'reason_type', 'reason_type_display',
            'grn_no', 'qc_no', 'supplier_name',
            'total_amount_base', 'created_at',
        ]


class DebitNoteDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    reason_type_display = serializers.CharField(source='get_reason_type_display', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True, default=None)
    qc_no = serializers.CharField(source='qc_inspection.qc_no', read_only=True, default=None)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    journal_entry_status = serializers.CharField(source='journal_entry.status', read_only=True, default=None)
    line_items = DebitNoteLineSerializer(many=True, read_only=True)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta:
        model = ProcurementDebitNote
        fields = [
            'id', 'debit_note_no', 'status', 'status_display',
            'reason_type', 'reason_type_display',
            'grn', 'grn_no', 'qc_inspection', 'qc_no',
            'purchase_order', 'supplier', 'supplier_name', 'purchase_payable',
            'gross_amount', 'tax_amount', 'total_amount',
            'currency', 'exchange_rate', 'total_amount_base',
            'journal_entry', 'journal_doc_no', 'journal_entry_status', 'ap_account',
            'remarks', 'rejected_at', 'rejection_reason',
            'created_at', 'last_updated_at',
            'line_items','can_submit',
            'signatory_details','signatory_history', 'intercompany',
        ]

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_can_submit(self,obj):
        if obj.status == DebitNoteStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
