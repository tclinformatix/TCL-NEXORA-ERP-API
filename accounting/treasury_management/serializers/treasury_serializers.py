from rest_framework import serializers

from accounting.treasury_management.models import TreasuryInstrument, TreasuryAccrual


class TreasuryAccrualSerializer(serializers.ModelSerializer):
    class Meta:
        model = TreasuryAccrual
        fields = ['id', 'accrual_date', 'amount', 'journal_entry', 'created_at']


class TreasuryInstrumentListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = TreasuryInstrument
        fields = ['id', 'reference_no', 'company', 'instrument_type', 'principal', 'rate',
                  'start_date', 'maturity_date', 'accrued_interest', 'status', 'status_display',
                  'created_at']


class TreasuryInstrumentDetailSerializer(serializers.ModelSerializer):
    accruals = TreasuryAccrualSerializer(many=True, read_only=True)

    class Meta:
        model = TreasuryInstrument
        fields = ['id', 'reference_no', 'company', 'instrument_type', 'principal', 'rate',
                  'start_date', 'maturity_date', 'bank_account', 'currency', 'gl_asset_account',
                  'interest_income_account', 'cost_center', 'accrued_interest', 'status',
                  'placement_journal_entry', 'maturity_journal_entry', 'created_at', 'accruals']
