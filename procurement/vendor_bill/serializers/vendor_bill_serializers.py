from rest_framework import serializers

from procurement.vendor_bill.models import VendorBill, VendorBillAdjustment, VendorBillLineItem
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils


class VendorBillLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True, default=None)
    grn_no = serializers.CharField(source='grn_line.grn.grn_no', read_only=True, default=None)
    match_status_display = serializers.CharField(source='get_line_match_status_display', read_only=True)
    charge_type_display = serializers.CharField(source='get_charge_type_display', read_only=True)
    vat_code = serializers.CharField(source='vat_tax_code.code', read_only=True, default=None)
    ait_code = serializers.CharField(source='ait_tax_code.code', read_only=True, default=None)

    class Meta:
        model = VendorBillLineItem
        fields = [
            'id', 'line_no', 'charge_type', 'charge_type_display',
            'grn_line', 'grn_no', 'po_line', 'item', 'item_name', 'item_sku',
            'po_unit_price', 'received_quantity', 'clearing_unit_cost',
            'billed_quantity', 'invoice_unit_price',
            'vat_tax_code', 'vat_code', 'vat_percentage', 'vat_amount',
            'ait_tax_code', 'ait_code', 'ait_percentage', 'ait_amount',
            'discount_amount', 'line_total',
            'expected_breakdown', 'clearing_amount_base',
            'price_variance', 'quantity_variance',
            'line_match_status', 'match_status_display',
        ]


class VendorBillAdjustmentSerializer(serializers.ModelSerializer):
    signed_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = VendorBillAdjustment
        fields = [
            'id', 'po_adjustment', 'sequence', 'name', 'direction', 'in_item_cost',
            'expected_amount', 'amount', 'amount_overridden', 'signed_amount',
        ]


class VendorBillListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    match_status_display = serializers.CharField(source='get_match_status_display', read_only=True)
    bill_type_display = serializers.CharField(source='get_bill_type_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)

    class Meta:
        model = VendorBill
        fields = [
            'id', 'bill_no', 'bill_type', 'bill_type_display',
            'supplier_invoice_no', 'supplier_invoice_date',
            'status', 'status_display', 'match_status', 'match_status_display',
            'supplier', 'supplier_name', 'purchase_order', 'po_no',
            'total_payable', 'total_payable_base', 'currency', 'created_at',
        ]


class VendorBillDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    match_status_display = serializers.CharField(source='get_match_status_display', read_only=True)
    bill_type_display = serializers.CharField(source='get_bill_type_display', read_only=True)
    payment_status_display = serializers.CharField(source='get_payment_status_display', read_only=True)
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True, default=None)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    # The bill posts to AP on approval; its voucher waits in the voucher approval queue.
    journal_entry_status = serializers.CharField(source='journal_entry.status', read_only=True, default=None)
    line_items = VendorBillLineSerializer(many=True, read_only=True)
    adjustments = VendorBillAdjustmentSerializer(many=True, read_only=True)
    tax_summary = serializers.SerializerMethodField()
    # Dynamic signatory approval chain (consumed by the frontend SignatoryCard).
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    open_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    settlement_history = serializers.SerializerMethodField()

    class Meta:
        model = VendorBill
        fields = [
            'id', 'bill_no', 'bill_type', 'bill_type_display',
            'supplier_invoice_no', 'supplier_invoice_date',
            'supplier_invoice_received_date',
            'status', 'status_display', 'match_status', 'match_status_display',
            'payment_status', 'payment_status_display',
            'company', 'purchase_order', 'po_no', 'supplier', 'supplier_name',
            'gross_amount', 'discount_amount', 'vat_amount', 'ait_amount',
            'adjustment_added_amount', 'adjustment_deducted_amount',
            'other_charges', 'total_payable', 'price_variance_amount',
            'currency', 'exchange_rate', 'total_payable_base', 'settled_amount',
            'credited_amount', 'advance_adjusted_amount', 'open_amount',
            'payment_hold', 'hold_reason', 'settlement_history',
            'journal_entry', 'journal_doc_no', 'journal_entry_status', 'ap_account', 'clearing_account',
            'remarks', 'rejected_at', 'rejection_reason',
            'created_at', 'last_updated_at',
            'tax_summary', 'line_items', 'adjustments',
            'signatory_details', 'signatory_history',
        ]

    def to_representation(self, instance):
        """
        Each line also carries its share of every bill charge/deduction and its net payable
        (line total + VAT − AIT ± those shares), so the line table can show them as columns.
        """
        from decimal import Decimal
        from procurement.vendor_bill.utils.line_breakdown import line_adjustment_shares

        data = super().to_representation(instance)
        lines = list(instance.line_items.all())
        adjustments = list(instance.adjustments.all())
        shares = line_adjustment_shares(lines, adjustments)
        by_pk = {str(l.pk): l for l in lines}
        for row in data.get('line_items') or []:
            line = by_pk.get(str(row.get('id')))
            if line is None:
                continue
            line_shares = shares.get(line.pk, {})
            signed = sum(
                (line_shares.get(a.pk, Decimal('0')) * (1 if a.direction == 'ADD' else -1) for a in adjustments),
                Decimal('0'),
            )
            row['adjustment_shares'] = {str(k): str(v) for k, v in line_shares.items()}
            row['expected_discount_amount'] = (
                str(Decimal(str((line.expected_breakdown or {}).get('discount') or 0)))
                if line.expected_breakdown is not None else None
            )
            row['net_amount'] = str(
                Decimal(line.line_total or 0) + Decimal(line.vat_amount or 0)
                - Decimal(line.ait_amount or 0) + signed
            )
        return data

    def get_settlement_history(self, obj):
        """Payments, adjustments and debit notes on this bill in date order, with the running balance."""
        from procurement.vendor_advance.utils.bill_history import bill_settlement_history
        return bill_settlement_history(obj)

    def get_signatory_details(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        return ERPSignatoryApprovalUtils.get_signatory_details(request, obj)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        return ERPSignatoryApprovalUtils.get_signatory_history(request, obj)

    def get_tax_summary(self, obj):
        from accounting.tax_management.utils.tax_summary_service import TaxSummaryService
        from decimal import Decimal
        rows = []
        for line in obj.line_items.all():
            taxable = (Decimal(line.billed_quantity or 0) * Decimal(line.invoice_unit_price or 0)
                       - Decimal(line.discount_amount or 0))
            rows.append({
                'vat_code': line.vat_tax_code.code if line.vat_tax_code_id else None,
                'vat_rate': line.vat_percentage, 'vat_base': taxable, 'vat_amount': line.vat_amount,
                'ait_code': line.ait_tax_code.code if line.ait_tax_code_id else None,
                'ait_rate': line.ait_percentage, 'ait_base': taxable, 'ait_amount': line.ait_amount,
            })
        return TaxSummaryService.summarize(rows)
