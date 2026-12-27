from rest_framework import serializers
from procurement.purchase_payable.models import ProcurementAccountingConfig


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
