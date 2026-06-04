from rest_framework import serializers

from procurement.purchase_debit_note.models import (
    ProcurementDebitNote, ProcurementDebitNoteLineItem,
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
    line_items = DebitNoteLineSerializer(many=True, read_only=True)

    class Meta:
        model = ProcurementDebitNote
        fields = [
            'id', 'debit_note_no', 'status', 'status_display',
            'reason_type', 'reason_type_display',
            'grn', 'grn_no', 'qc_inspection', 'qc_no',
            'purchase_order', 'supplier', 'supplier_name', 'purchase_payable',
            'gross_amount', 'tax_amount', 'total_amount',
            'currency', 'exchange_rate', 'total_amount_base',
            'journal_entry', 'journal_doc_no', 'ap_account',
            'remarks', 'rejected_at', 'rejection_reason',
            'created_at', 'last_updated_at',
            'line_items',
        ]
