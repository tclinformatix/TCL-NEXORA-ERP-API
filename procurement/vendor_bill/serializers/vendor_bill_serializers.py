from rest_framework import serializers

from procurement.vendor_bill.models import VendorBill, VendorBillLineItem


class VendorBillLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True, default=None)
    grn_no = serializers.CharField(source='grn_line.grn.grn_no', read_only=True, default=None)
    match_status_display = serializers.CharField(source='get_line_match_status_display', read_only=True)

    class Meta:
        model = VendorBillLineItem
        fields = [
            'id', 'line_no', 'grn_line', 'grn_no', 'po_line', 'item', 'item_name', 'item_sku',
            'po_unit_price', 'received_quantity', 'clearing_unit_cost',
            'billed_quantity', 'invoice_unit_price',
            'vat_percentage', 'vat_amount', 'ait_percentage', 'ait_amount',
            'discount_amount', 'line_total',
            'price_variance', 'quantity_variance',
            'line_match_status', 'match_status_display',
        ]


class VendorBillListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    match_status_display = serializers.CharField(source='get_match_status_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)

    class Meta:
        model = VendorBill
        fields = [
            'id', 'bill_no', 'supplier_invoice_no', 'supplier_invoice_date',
            'status', 'status_display', 'match_status', 'match_status_display',
            'supplier', 'supplier_name', 'purchase_order', 'po_no',
            'total_payable', 'total_payable_base', 'currency', 'created_at',
        ]


class VendorBillDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    match_status_display = serializers.CharField(source='get_match_status_display', read_only=True)
    payment_status_display = serializers.CharField(source='get_payment_status_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    line_items = VendorBillLineSerializer(many=True, read_only=True)

    class Meta:
        model = VendorBill
        fields = [
            'id', 'bill_no', 'supplier_invoice_no', 'supplier_invoice_date',
            'supplier_invoice_received_date',
            'status', 'status_display', 'match_status', 'match_status_display',
            'payment_status', 'payment_status_display',
            'company', 'purchase_order', 'po_no', 'supplier', 'supplier_name',
            'gross_amount', 'discount_amount', 'vat_amount', 'ait_amount',
            'other_charges', 'total_payable', 'price_variance_amount',
            'currency', 'exchange_rate', 'total_payable_base', 'settled_amount',
            'journal_entry', 'journal_doc_no', 'ap_account', 'clearing_account',
            'remarks', 'rejected_at', 'rejection_reason',
            'created_at', 'last_updated_at',
            'line_items',
        ]
