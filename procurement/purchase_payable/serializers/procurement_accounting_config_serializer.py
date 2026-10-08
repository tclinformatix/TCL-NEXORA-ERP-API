from rest_framework import serializers
from ..models import ProcurementAccountingConfig


def employee_subledger_policy(account, company_id=None):
    """
    The active sub-ledger policy that lets ``account`` be tagged with an EMPLOYEE entity.

    Returns ``None`` when the account carries no such policy. Kept module-level because both
    the write validation and the read-side readiness flag need the same question answered.
    """
    if account is None:
        return None

    from accounting.subsidiary_ledger_management.models import AccountSubLedgerPolicy

    policies = AccountSubLedgerPolicy.objects.filter(
        account=account, allow_employee=True, is_active=True,
    )
    if company_id is not None:
        policies = policies.filter(company_id=company_id)
    return policies.first()


class SupplierAdvanceAccountValidationMixin:
    """Advance to suppliers is money the supplier owes us in kind — it must be an ASSET account."""

    def validate_supplier_advance_account(self, account):
        if account is not None and getattr(account, 'account_type', None) != 'ASSET':
            raise serializers.ValidationError('The Supplier Advance account must be an ASSET account.')
        return account


class EmployeePurchaseAccountValidationMixin:
    """
    The employee purchase control account is a running balance owed to or by one named buyer,
    so it is only meaningful as an ASSET account that can be tagged per employee.

    Rejecting a policy-less account here rather than at posting time is deliberate: without the
    EMPLOYEE sub-ledger policy the config saves cleanly and the feature then fails much later,
    deep inside ``PostingEngine``, with a message naming a GL account and no mention of the
    missing policy. Finance would have no way to connect the two.
    """

    def _company_for_validation(self):
        company = self.initial_data.get('company') if getattr(self, 'initial_data', None) else None
        if company:
            return company
        return getattr(self.instance, 'company_id', None)

    def validate_employee_purchase_account(self, account):
        if account is None:
            return account

        if getattr(account, 'account_type', None) != 'ASSET':
            raise serializers.ValidationError('The Employee Purchase account must be an ASSET account.')

        # A header groups its children and is never posted to, so picking one would fail at
        # posting time. The COA pickers hide headers, but this config screen lists every
        # account, so the guard belongs here.
        if getattr(account, 'is_header', False):
            raise serializers.ValidationError(
                f"Account {account.code} - {account.name} is a header account, which cannot be "
                "posted to. Pick the postable account beneath it."
            )

        if getattr(account, 'is_active', True) is False:
            raise serializers.ValidationError(
                f"Account {account.code} - {account.name} is inactive."
            )

        if employee_subledger_policy(account, self._company_for_validation()) is None:
            raise serializers.ValidationError(
                f"Account {account.code} - {account.name} has no active EMPLOYEE sub-ledger policy, "
                "so employee-settled purchases could not be posted against a named buyer. "
                "Add one under Accounting Configuration > Sub-ledger Policies (allow Employee, "
                "strictness Required), then select the account here."
            )
        return account


class ProcurementAccountingConfigListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)
    default_ap_account_name = serializers.CharField(source='default_ap_account.name', read_only=True, default=None)
    default_ap_account_code = serializers.CharField(source='default_ap_account.code', read_only=True, default=None)
    default_grn_journal_name = serializers.CharField(source='default_grn_journal.name', read_only=True, default=None)

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'id', 'company', 'company_name',
            'default_ap_account', 'default_ap_account_name', 'default_ap_account_code',
            'default_grn_journal', 'default_grn_journal_name',
            'price_tolerance_percentage',
            'created_at', 'updated_at',
        ]


class ProcurementAccountingConfigDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)

    default_ap_account_name = serializers.CharField(source='default_ap_account.name', read_only=True, default=None)
    default_ap_account_code = serializers.CharField(source='default_ap_account.code', read_only=True, default=None)

    default_grn_journal_name = serializers.CharField(source='default_grn_journal.name', read_only=True, default=None)
    default_grn_journal_category = serializers.CharField(source='default_grn_journal.category', read_only=True, default=None)

    debit_note_journal_name = serializers.CharField(source='debit_note_journal.name', read_only=True, default=None)
    debit_note_journal_category = serializers.CharField(source='debit_note_journal.category', read_only=True, default=None)

    purchase_returns_account_name = serializers.CharField(source='purchase_returns_account.name', read_only=True, default=None)
    purchase_returns_account_code = serializers.CharField(source='purchase_returns_account.code', read_only=True, default=None)

    rejected_goods_loss_account_name = serializers.CharField(source='rejected_goods_loss_account.name', read_only=True, default=None)
    rejected_goods_loss_account_code = serializers.CharField(source='rejected_goods_loss_account.code', read_only=True, default=None)

    vendor_bill_journal_name = serializers.CharField(source='vendor_bill_journal.name', read_only=True, default=None)
    vendor_bill_journal_category = serializers.CharField(source='vendor_bill_journal.category', read_only=True, default=None)

    grni_ap_account_name = serializers.CharField(source='grni_ap_account.name', read_only=True, default=None)
    grni_ap_account_code = serializers.CharField(source='grni_ap_account.code', read_only=True, default=None)

    input_vat_account_name = serializers.CharField(source='input_vat_account.name', read_only=True, default=None)
    input_vat_account_code = serializers.CharField(source='input_vat_account.code', read_only=True, default=None)

    ait_payable_account_name = serializers.CharField(source='ait_payable_account.name', read_only=True, default=None)
    ait_payable_account_code = serializers.CharField(source='ait_payable_account.code', read_only=True, default=None)

    purchase_price_variance_account_name = serializers.CharField(source='purchase_price_variance_account.name', read_only=True, default=None)
    purchase_price_variance_account_code = serializers.CharField(source='purchase_price_variance_account.code', read_only=True, default=None)

    landed_cost_clearing_account_name = serializers.CharField(source='landed_cost_clearing_account.name', read_only=True, default=None)
    landed_cost_clearing_account_code = serializers.CharField(source='landed_cost_clearing_account.code', read_only=True, default=None)
    other_po_charges_account_name = serializers.CharField(source='other_po_charges_account.name', read_only=True, default=None)
    other_po_charges_account_code = serializers.CharField(source='other_po_charges_account.code', read_only=True, default=None)
    supplier_advance_account_name = serializers.CharField(source='supplier_advance_account.name', read_only=True, default=None)
    supplier_advance_account_code = serializers.CharField(source='supplier_advance_account.code', read_only=True, default=None)
    employee_purchase_account_name = serializers.CharField(source='employee_purchase_account.name', read_only=True, default=None)
    employee_purchase_account_code = serializers.CharField(source='employee_purchase_account.code', read_only=True, default=None)
    employee_purchase_account_subledger_ready = serializers.SerializerMethodField()
    employee_purchase_account_subledger_strictness = serializers.SerializerMethodField()

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'id', 'company', 'company_name',
            # GRN / AP clearing
            'default_ap_account', 'default_ap_account_name', 'default_ap_account_code',
            'default_grn_journal', 'default_grn_journal_name', 'default_grn_journal_category',
            # QC rejection
            'debit_note_journal', 'debit_note_journal_name', 'debit_note_journal_category',
            'purchase_returns_account', 'purchase_returns_account_name', 'purchase_returns_account_code',
            'rejected_goods_loss_account', 'rejected_goods_loss_account_name', 'rejected_goods_loss_account_code',
            # Vendor Bill / GRNI
            'vendor_bill_journal', 'vendor_bill_journal_name', 'vendor_bill_journal_category',
            'grni_ap_account', 'grni_ap_account_name', 'grni_ap_account_code',
            'input_vat_account', 'input_vat_account_name', 'input_vat_account_code',
            'ait_payable_account', 'ait_payable_account_name', 'ait_payable_account_code',
            'purchase_price_variance_account', 'purchase_price_variance_account_name', 'purchase_price_variance_account_code',
            'landed_cost_clearing_account', 'landed_cost_clearing_account_name', 'landed_cost_clearing_account_code',
            'other_po_charges_account', 'other_po_charges_account_name', 'other_po_charges_account_code',
            'supplier_advance_account', 'supplier_advance_account_name', 'supplier_advance_account_code',
            'employee_purchase_account', 'employee_purchase_account_name', 'employee_purchase_account_code',
            'employee_purchase_account_subledger_ready', 'employee_purchase_account_subledger_strictness',
            'price_tolerance_percentage',
            'created_at', 'updated_at',
        ]

    def _employee_policy(self, obj):
        if '_employee_policy_cache' not in self.__dict__:
            self._employee_policy_cache = {}
        if obj.pk not in self._employee_policy_cache:
            self._employee_policy_cache[obj.pk] = employee_subledger_policy(
                obj.employee_purchase_account, obj.company_id,
            )
        return self._employee_policy_cache[obj.pk]

    def get_employee_purchase_account_subledger_ready(self, obj):
        """None when no account is set at all — "not configured" is not the same as "misconfigured"."""
        if obj.employee_purchase_account_id is None:
            return None
        return self._employee_policy(obj) is not None

    def get_employee_purchase_account_subledger_strictness(self, obj):
        policy = self._employee_policy(obj) if obj.employee_purchase_account_id else None
        return policy.strictness if policy else None


class ProcurementAccountingConfigCreateSerializer(SupplierAdvanceAccountValidationMixin, EmployeePurchaseAccountValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'company',
            'default_ap_account',
            'default_grn_journal',
            'debit_note_journal',
            'purchase_returns_account',
            'rejected_goods_loss_account',
            'vendor_bill_journal',
            'grni_ap_account',
            'supplier_advance_account',
            'input_vat_account',
            'ait_payable_account',
            'purchase_price_variance_account',
            'landed_cost_clearing_account',
            'other_po_charges_account',
            'employee_purchase_account',
            'price_tolerance_percentage',
        ]


class ProcurementAccountingConfigUpdateSerializer(SupplierAdvanceAccountValidationMixin, EmployeePurchaseAccountValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'default_ap_account',
            'default_grn_journal',
            'debit_note_journal',
            'purchase_returns_account',
            'rejected_goods_loss_account',
            'vendor_bill_journal',
            'grni_ap_account',
            'supplier_advance_account',
            'input_vat_account',
            'ait_payable_account',
            'purchase_price_variance_account',
            'landed_cost_clearing_account',
            'other_po_charges_account',
            'employee_purchase_account',
            'price_tolerance_percentage',
        ]


class ProcurementAccountingConfigCoreCreateSerializer(serializers.ModelSerializer):
    """Create the config with the core procurement fields (company + default_ap_account required)."""

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'company',
            'default_ap_account',
            'default_grn_journal',
            'purchase_returns_account',
            'debit_note_journal',
            'vendor_bill_journal',
            'price_tolerance_percentage',
            'purchase_price_variance_account',
            'landed_cost_clearing_account',
            'other_po_charges_account',
        ]


class ProcurementAccountingConfigCoreUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'default_ap_account',
            'default_grn_journal',
            'purchase_returns_account',
            'debit_note_journal',
            'vendor_bill_journal',
            'price_tolerance_percentage',
            'purchase_price_variance_account',
            'landed_cost_clearing_account',
            'other_po_charges_account',
        ]


class ProcurementAccountingConfigInventoryUpdateSerializer(SupplierAdvanceAccountValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'rejected_goods_loss_account',
            'grni_ap_account',
            'supplier_advance_account',
        ]


class ProcurementAccountingConfigInventoryCreateSerializer(SupplierAdvanceAccountValidationMixin, serializers.ModelSerializer):
    """Create the config from the inventory group when no config exists yet."""

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'company',
            'rejected_goods_loss_account',
            'grni_ap_account',
            'supplier_advance_account',
        ]


class ProcurementAccountingConfigTaxUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'input_vat_account',
            'ait_payable_account',
        ]


class ProcurementAccountingConfigTaxCreateSerializer(serializers.ModelSerializer):
    """Create the config from the tax group when no config exists yet."""

    class Meta:
        model = ProcurementAccountingConfig
        fields = [
            'company',
            'input_vat_account',
            'ait_payable_account',
        ]

