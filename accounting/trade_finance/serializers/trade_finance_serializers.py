from rest_framework import serializers

from accounting.trade_finance.models import (
    LetterOfCredit, LCAmendment, LCShipment, BankGuarantee, BGClaim,
)


class LCAmendmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = LCAmendment
        fields = ['id', 'amendment_date', 'new_amount', 'new_expiry_date', 'note', 'created_at']


class LCShipmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = LCShipment
        fields = ['id', 'shipment_date', 'document_ref', 'note', 'created_at']


class LCListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = LetterOfCredit
        fields = ['id', 'lc_no', 'company', 'beneficiary_name', 'lc_type', 'amount', 'currency',
                  'margin_amount', 'commission', 'issue_date', 'expiry_date', 'status',
                  'status_display', 'created_at']


class LCDetailSerializer(serializers.ModelSerializer):
    amendments = LCAmendmentSerializer(many=True, read_only=True)
    shipments = LCShipmentSerializer(many=True, read_only=True)

    class Meta:
        model = LetterOfCredit
        fields = ['id', 'lc_no', 'company', 'beneficiary_name', 'lc_type', 'issuing_bank_account',
                  'amount', 'currency', 'margin_pct', 'margin_amount', 'commission', 'charges',
                  'issue_date', 'expiry_date', 'status', 'margin_account', 'commission_expense_account',
                  'settlement_account', 'cost_center', 'margin_journal_entry', 'settlement_journal_entry',
                  'created_at', 'amendments', 'shipments']


class BGClaimSerializer(serializers.ModelSerializer):
    class Meta:
        model = BGClaim
        fields = ['id', 'claim_date', 'amount', 'note', 'journal_entry', 'created_at']


class BGListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = BankGuarantee
        fields = ['id', 'bg_no', 'company', 'bg_type', 'beneficiary_name', 'amount', 'currency',
                  'margin_amount', 'commission', 'issue_date', 'expiry_date', 'status',
                  'status_display', 'created_at']


class BGDetailSerializer(serializers.ModelSerializer):
    claims = BGClaimSerializer(many=True, read_only=True)

    class Meta:
        model = BankGuarantee
        fields = ['id', 'bg_no', 'company', 'bg_type', 'beneficiary_name', 'issuing_bank_account',
                  'amount', 'currency', 'margin_amount', 'commission', 'issue_date', 'expiry_date',
                  'status', 'margin_account', 'commission_expense_account', 'claim_expense_account',
                  'cost_center', 'margin_journal_entry', 'created_at', 'claims']
