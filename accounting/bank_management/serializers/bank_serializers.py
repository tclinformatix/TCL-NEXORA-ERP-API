from rest_framework import serializers

from accounting.bank_management.models import (
    Bank, BankBranch, BankAccount, TreasuryAccountingConfig,
    BankTransaction, BankTransactionStatusHistory, BankAccountStatusHistory,
)


# ── Bank ─────────────────────────────────────────────────────────────────────
class BankSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    # Annotated by the list endpoint only, so this reads it defensively: the
    # single-object and write paths reuse this serializer and never carry the
    # annotation, and they must not blow up looking for it. Branches stay
    # optional by design — the count only lets the UI point out a bank with none.
    branch_count = serializers.SerializerMethodField()

    class Meta:
        model = Bank
        fields = [
            'id', 'company', 'company_name', 'name', 'short_name',
            'swift_code', 'country', 'address',
            'contact_information', 'status', 'is_active', 'branch_count', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']

    def get_branch_count(self, obj):
        return getattr(obj, 'branch_count', None)


class BankBranchSerializer(serializers.ModelSerializer):
    bank_name = serializers.CharField(source='bank.name', read_only=True)

    class Meta:
        model = BankBranch
        fields = [
            'id', 'bank', 'bank_name', 'branch_code', 'branch_name', 'bank_routing',
            'address', 'contact_information', 'is_active', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']


# ── Bank Account ─────────────────────────────────────────────────────────────
class BankAccountListSerializer(serializers.ModelSerializer):
    bank_name = serializers.CharField(source='bank.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    account_type_display = serializers.CharField(source='get_account_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = BankAccount
        fields = [
            'id', 'bank', 'bank_name', 'account_number', 'account_name',
            'account_type', 'account_type_display', 'currency', 'currency_code',
            'status', 'status_display', 'is_active', 'created_at',
        ]


class BankAccountDetailSerializer(serializers.ModelSerializer):
    bank_name = serializers.CharField(source='bank.name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    tagged_account_code = serializers.CharField(source='tagged_ledger_account.code', read_only=True)
    tagged_account_name=serializers.CharField(source='tagged_ledger_account.name', read_only=True)
    # Derived from a linked branch when present (see BankAccount.save()).
    branch_name = serializers.CharField(required=False, allow_blank=True, max_length=100)

    class Meta:
        model = BankAccount
        fields = [
            'id', 'bank', 'bank_name', 'company', 'branch', 'tagged_ledger_account',
            'tagged_account_code','tagged_account_name','currency', 'currency_code', 'branch_name',
            'account_number', 'account_name', 'iban', 'account_type',
            'address', 'city', 'zip_code', 'opening_date', 'closing_date',
            'status', 'last_reconciled_at', 'is_active', 'created_at',
        ]
        read_only_fields = ['id', 'company', 'last_reconciled_at', 'created_at']


class BankAccountCreateSerializer(serializers.ModelSerializer):
    # Optional here: when a registered branch is picked the model derives the
    # branch name from it; a free-text name is only needed when no branch FK is set.
    branch_name = serializers.CharField(required=False, allow_blank=True, max_length=100)

    class Meta:
        model = BankAccount
        fields = [
            'bank', 'branch', 'tagged_ledger_account', 'currency', 'branch_name',
            'account_number', 'account_name', 'iban', 'account_type',
            'address', 'city', 'zip_code', 'opening_date',
        ]

    def validate(self, data):
        if not data.get('tagged_ledger_account'):
            raise serializers.ValidationError(
                {'tagged_ledger_account': 'A tagged ledger (cash) account is required.'})
        # Branch name is auto-derived from a linked branch; otherwise it is required.
        if not data.get('branch') and not (data.get('branch_name') or '').strip():
            raise serializers.ValidationError(
                {'branch_name': 'Branch name is required when no registered branch is selected.'})
        return data


class BankAccountStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAccountStatusHistory
        fields = ['id', 'from_status', 'to_status', 'action_note', 'acted_at', 'acted_by']


# ── Treasury config ──────────────────────────────────────────────────────────
class TreasuryAccountingConfigSerializer(serializers.ModelSerializer):
    # Labels for every Account/Journal/CostCenter FK, so the frontend can render the saved
    # value ("code — name") in edit mode without an extra lookup per field.
    field_labels = serializers.SerializerMethodField()

    class Meta:
        model = TreasuryAccountingConfig
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_field_labels(self, obj):
        labels = {}
        for field in obj._meta.concrete_fields:
            if not field.is_relation or not field.many_to_one:
                continue
            related = getattr(obj, field.name, None)
            if related is None:
                continue
            code = getattr(related, 'code', None)
            # CostCenter carries no generic `.name` — it's `cost_center_name`.
            name = getattr(related, 'name', None) or getattr(related, 'cost_center_name', None)
            if code or name:
                labels[field.name] = {'code': code, 'name': name}
        return labels


# ── Bank transaction ─────────────────────────────────────────────────────────
class BankTransactionListSerializer(serializers.ModelSerializer):
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)
    txn_type_display = serializers.CharField(source='get_txn_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = BankTransaction
        fields = [
            'id', 'txn_no', 'bank_account', 'bank_account_number', 'txn_type',
            'txn_type_display', 'direction', 'txn_date', 'amount', 'base_amount',
            'currency', 'status', 'status_display', 'created_at',
        ]


class BankTransactionDetailSerializer(serializers.ModelSerializer):
    status_history = serializers.SerializerMethodField()

    class Meta:
        model = BankTransaction
        fields = [
            'id', 'txn_no', 'company', 'bank_account', 'txn_type', 'direction',
            'txn_date', 'value_date', 'amount', 'currency', 'fx_rate', 'base_amount',
            'counterparty_account', 'subsidiary_entity', 'cost_center', 'narration',
            'reference', 'status', 'journal_entry', 'reversal_of', 'posted_at',
            'created_at', 'status_history',
        ]

    def get_status_history(self, obj):
        return [
            {'from_status': h.from_status, 'to_status': h.to_status,
             'action_note': h.action_note, 'acted_at': h.acted_at}
            for h in obj.status_history.all()
        ]
