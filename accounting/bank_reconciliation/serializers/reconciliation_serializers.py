from rest_framework import serializers

from accounting.bank_reconciliation.models import (
    BankStatement, BankStatementLine, Reconciliation,
)


class BankStatementLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankStatementLine
        fields = [
            'id', 'line_date', 'value_date', 'description', 'bank_ref', 'amount',
            'match_status', 'matched_journal_line', 'matched_bank_transaction', 'confidence',
        ]


class BankStatementListSerializer(serializers.ModelSerializer):
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)
    line_count = serializers.SerializerMethodField()

    class Meta:
        model = BankStatement
        fields = [
            'id', 'bank_account', 'bank_account_number', 'statement_date', 'period_start',
            'period_end', 'opening_balance', 'closing_balance', 'source_format', 'status',
            'line_count', 'created_at',
        ]

    def get_line_count(self, obj):
        return obj.lines.count()


class BankStatementDetailSerializer(BankStatementListSerializer):
    lines = BankStatementLineSerializer(many=True, read_only=True)

    class Meta(BankStatementListSerializer.Meta):
        fields = BankStatementListSerializer.Meta.fields + ['lines', 'import_ref']


class ReconciliationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Reconciliation
        fields = [
            'id', 'company', 'bank_account', 'period', 'statement', 'gl_balance',
            'statement_balance', 'reconciled_balance', 'status', 'created_at',
            'closed_at', 'closed_by',
        ]
