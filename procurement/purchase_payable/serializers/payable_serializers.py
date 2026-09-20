from rest_framework import serializers
from procurement.purchase_payable.models import (
    PurchasePayableRecord, PurchasePayableLineItem, ProcurementAccountingConfig,
)


class PurchasePayableLineItemSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True, default=None)
    item_sku = serializers.CharField(source='item.sku', read_only=True, default=None)
    po_line_no = serializers.IntegerField(source='po_line.line_no', read_only=True)

    class Meta:
        model = PurchasePayableLineItem
        fields = [
            'id', 'line_no',
            'grn_line', 'po_line', 'po_line_no',
            'item', 'item_name', 'item_sku',
            'accepted_quantity', 'unit_cost',
            'gross_amount', 'discount_amount', 'adjustment_amount', 'clearing_amount',
            'tax_amount', 'vat_amount', 'ait_amount',
            'landed_cost', 'line_total',
        ]


class PurchasePayableListSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True)
    outstanding_amount = serializers.SerializerMethodField()

    class Meta:
        model = PurchasePayableRecord
        fields = [
            'id', 'status',
            'grn', 'grn_no',
            'purchase_order', 'po_no',
            'supplier', 'supplier_name',
            'total_amount_base', 'settled_amount', 'outstanding_amount',
            'currency',
            'created_at',
        ]

    def get_outstanding_amount(self, obj):
        from decimal import Decimal
        return max(Decimal('0'), (obj.total_amount_base or Decimal('0')) - (obj.settled_amount or Decimal('0')))


class PurchasePayableDetailSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True)
    ap_account_name = serializers.CharField(source='ap_account.name', read_only=True, default=None)
    ap_account_code = serializers.CharField(source='ap_account.code', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='ap_journal_entry.doc_no', read_only=True, default=None)
    outstanding_amount = serializers.SerializerMethodField()
    tax_summary = serializers.SerializerMethodField()
    line_items = PurchasePayableLineItemSerializer(many=True, read_only=True)

    class Meta:
        model = PurchasePayableRecord
        fields = [
            'id', 'status',
            'grn', 'grn_no',
            'purchase_order', 'po_no',
            'requisition',
            'supplier', 'supplier_name',
            'gross_amount', 'discount_amount', 'adjustment_amount', 'clearing_amount',
            'tax_amount', 'landed_cost_amount', 'total_amount',
            'billed_amount', 'billed_landed_amount',
            'currency', 'exchange_rate', 'total_amount_base',
            'settled_amount', 'outstanding_amount',
            'ap_journal_entry', 'journal_doc_no',
            'ap_account', 'ap_account_name', 'ap_account_code',
            'is_system_created',
            'created_at', 'last_updated_at',
            'tax_summary', 'line_items',
        ]

    def get_outstanding_amount(self, obj):
        from decimal import Decimal
        return max(Decimal('0'), (obj.total_amount_base or Decimal('0')) - (obj.settled_amount or Decimal('0')))

    def get_tax_summary(self, obj):
        from accounting.tax_management.utils.tax_summary_service import TaxSummaryService
        rows = [{
            'vat_rate': None, 'vat_base': li.gross_amount - li.discount_amount, 'vat_amount': li.vat_amount,
            'ait_rate': None, 'ait_base': li.gross_amount - li.discount_amount, 'ait_amount': li.ait_amount,
        } for li in obj.line_items.all()]
        return TaxSummaryService.summarize(rows)


class ProcurementAccountingConfigSerializer(serializers.ModelSerializer):
    ap_account_name = serializers.CharField(source='default_ap_account.name', read_only=True, default=None)
    ap_account_code = serializers.CharField(source='default_ap_account.code', read_only=True, default=None)
    journal_name = serializers.CharField(source='default_grn_journal.name', read_only=True, default=None)
    journal_category = serializers.CharField(source='default_grn_journal.category', read_only=True, default=None)

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'id', 'company',
            'default_ap_account', 'ap_account_name', 'ap_account_code',
            'default_grn_journal', 'journal_name', 'journal_category',
            # QC rejection accounting
            'debit_note_journal', 'purchase_returns_account', 'rejected_goods_loss_account',
            # Vendor Bill / GRNI accounting
            'vendor_bill_journal', 'grni_ap_account', 'input_vat_account',
            'ait_payable_account', 'purchase_price_variance_account',
            'landed_cost_clearing_account', 'other_po_charges_account', 'price_tolerance_percentage',
            'created_at', 'updated_at',
        ]
