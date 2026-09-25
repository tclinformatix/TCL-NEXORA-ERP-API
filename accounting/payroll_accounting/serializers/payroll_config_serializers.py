"""
Serializers for PayrollAccountingConfig.

Per-purpose classes rather than one serializer with dynamic fields, matching
``procurement/purchase_payable/serializers``. FK display comes from read-only ``source=``
fields so the configuration UI can render a code and a name without a second round trip.

The grouped Create/Update pairs back the partial setters — an admin configuring the expense
side should not have to re-send the payment accounts, and a partial POST must not blank the
fields it omits.
"""

from rest_framework import serializers

from accounting.payroll_accounting.models import PayrollAccountingConfig


# Account roles that must all be non-null before payroll can post. Kept in sync with
# config_resolver.REQUIRED_CONFIG_FIELDS, which is what the posting path actually enforces.
_REQUIRED_FOR_POSTING = ('payroll_journal', 'basic_salary_expense', 'salary_payable')


class PayrollAccountingConfigListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)
    payroll_journal_name = serializers.CharField(source='payroll_journal.name', read_only=True, default=None)
    salary_payable_name = serializers.CharField(source='salary_payable.name', read_only=True, default=None)
    salary_payable_code = serializers.CharField(source='salary_payable.code', read_only=True, default=None)
    is_postable = serializers.SerializerMethodField()

    class Meta:
        model = PayrollAccountingConfig
        fields = [
            'id', 'company', 'company_name',
            'payroll_journal', 'payroll_journal_name',
            'salary_payable', 'salary_payable_name', 'salary_payable_code',
            'is_postable',
            'created_at', 'updated_at',
        ]

    def get_is_postable(self, obj):
        return all(getattr(obj, f'{f}_id', None) is not None for f in _REQUIRED_FOR_POSTING)


class PayrollAccountingConfigDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)

    # Journals
    payroll_journal_name = serializers.CharField(source='payroll_journal.name', read_only=True, default=None)
    payroll_journal_category = serializers.CharField(source='payroll_journal.category', read_only=True, default=None)
    disbursement_journal_name = serializers.CharField(source='disbursement_journal.name', read_only=True, default=None)
    disbursement_journal_category = serializers.CharField(source='disbursement_journal.category', read_only=True, default=None)
    bank_payment_journal_name = serializers.CharField(source='bank_payment_journal.name', read_only=True, default=None)
    cash_payment_journal_name = serializers.CharField(source='cash_payment_journal.name', read_only=True, default=None)
    cheque_payment_journal_name = serializers.CharField(source='cheque_payment_journal.name', read_only=True, default=None)

    # Expense
    basic_salary_expense_name = serializers.CharField(source='basic_salary_expense.name', read_only=True, default=None)
    basic_salary_expense_code = serializers.CharField(source='basic_salary_expense.code', read_only=True, default=None)
    allowance_expense_default_name = serializers.CharField(source='allowance_expense_default.name', read_only=True, default=None)
    allowance_expense_default_code = serializers.CharField(source='allowance_expense_default.code', read_only=True, default=None)
    overtime_expense_name = serializers.CharField(source='overtime_expense.name', read_only=True, default=None)
    overtime_expense_code = serializers.CharField(source='overtime_expense.code', read_only=True, default=None)
    bonus_expense_name = serializers.CharField(source='bonus_expense.name', read_only=True, default=None)
    bonus_expense_code = serializers.CharField(source='bonus_expense.code', read_only=True, default=None)

    # Liability / control
    salary_payable_name = serializers.CharField(source='salary_payable.name', read_only=True, default=None)
    salary_payable_code = serializers.CharField(source='salary_payable.code', read_only=True, default=None)
    tax_payable_name = serializers.CharField(source='tax_payable.name', read_only=True, default=None)
    tax_payable_code = serializers.CharField(source='tax_payable.code', read_only=True, default=None)
    other_deductions_payable_default_name = serializers.CharField(source='other_deductions_payable_default.name', read_only=True, default=None)
    other_deductions_payable_default_code = serializers.CharField(source='other_deductions_payable_default.code', read_only=True, default=None)
    mess_fooding_payable_name = serializers.CharField(source='mess_fooding_payable.name', read_only=True, default=None)
    mess_fooding_payable_code = serializers.CharField(source='mess_fooding_payable.code', read_only=True, default=None)

    # Employee control
    employee_loan_receivable_name = serializers.CharField(source='employee_loan_receivable.name', read_only=True, default=None)
    employee_loan_receivable_code = serializers.CharField(source='employee_loan_receivable.code', read_only=True, default=None)
    employee_advance_name = serializers.CharField(source='employee_advance.name', read_only=True, default=None)
    employee_advance_code = serializers.CharField(source='employee_advance.code', read_only=True, default=None)
    loan_interest_income_name = serializers.CharField(source='loan_interest_income.name', read_only=True, default=None)
    loan_interest_income_code = serializers.CharField(source='loan_interest_income.code', read_only=True, default=None)

    # Opening balances
    employee_control_opening_balance_name = serializers.CharField(source='employee_control_opening_balance.name', read_only=True, default=None)
    employee_control_opening_balance_code = serializers.CharField(source='employee_control_opening_balance.code', read_only=True, default=None)

    # Payment sources
    default_payroll_bank_account_number = serializers.CharField(source='default_payroll_bank_account.account_number', read_only=True, default=None)
    default_payroll_bank_name = serializers.CharField(source='default_payroll_bank_account.bank.name', read_only=True, default=None)
    default_cash_account_name = serializers.CharField(source='default_cash_account.name', read_only=True, default=None)
    default_cash_account_code = serializers.CharField(source='default_cash_account.code', read_only=True, default=None)


    is_postable = serializers.SerializerMethodField()
    missing_required_fields = serializers.SerializerMethodField()

    class Meta:
        model = PayrollAccountingConfig
        fields = [
            'id', 'company', 'company_name',
            # Journals
            'payroll_journal', 'payroll_journal_name', 'payroll_journal_category',
            'disbursement_journal', 'disbursement_journal_name', 'disbursement_journal_category',
            'bank_payment_journal', 'bank_payment_journal_name',
            'cash_payment_journal', 'cash_payment_journal_name',
            'cheque_payment_journal', 'cheque_payment_journal_name',
            # Expense
            'basic_salary_expense', 'basic_salary_expense_name', 'basic_salary_expense_code',
            'allowance_expense_default', 'allowance_expense_default_name', 'allowance_expense_default_code',
            'overtime_expense', 'overtime_expense_name', 'overtime_expense_code',
            'bonus_expense', 'bonus_expense_name', 'bonus_expense_code',
            # Liability / control
            'salary_payable', 'salary_payable_name', 'salary_payable_code',
            'tax_payable', 'tax_payable_name', 'tax_payable_code',
            'other_deductions_payable_default', 'other_deductions_payable_default_name',
            'other_deductions_payable_default_code',
            'mess_fooding_payable', 'mess_fooding_payable_name', 'mess_fooding_payable_code',
            # Employee control
            'employee_loan_receivable', 'employee_loan_receivable_name', 'employee_loan_receivable_code',
            'employee_advance', 'employee_advance_name', 'employee_advance_code',
            'loan_interest_income', 'loan_interest_income_name', 'loan_interest_income_code',
            # Opening balances
            'employee_control_opening_balance', 'employee_control_opening_balance_name',
            'employee_control_opening_balance_code',
            # Payment sources
            'default_payroll_bank_account', 'default_payroll_bank_account_number', 'default_payroll_bank_name',
            'default_cash_account', 'default_cash_account_name', 'default_cash_account_code',
                    # Readiness
            'is_postable', 'missing_required_fields',
            'created_at', 'updated_at',
        ]

    def get_is_postable(self, obj):
        return not self.get_missing_required_fields(obj)

    def get_missing_required_fields(self, obj):
        return [f for f in _REQUIRED_FOR_POSTING if getattr(obj, f'{f}_id', None) is None]


class _PayrollConfigValidationMixin:
    """
    Business validation shared by every write serializer.

    Account *type* is checked here rather than at posting time on purpose: mapping salary
    expense to a liability account is a configuration mistake, and catching it when the
    admin saves is far better than at month end when payroll will not post.
    """

    # field name -> (allowed account types, human description)
    ACCOUNT_TYPE_RULES = {
        'basic_salary_expense': (('EXPENSE', 'EXPENDITURE'), 'an expense account'),
        'allowance_expense_default': (('EXPENSE', 'EXPENDITURE'), 'an expense account'),
        'overtime_expense': (('EXPENSE', 'EXPENDITURE'), 'an expense account'),
        'bonus_expense': (('EXPENSE', 'EXPENDITURE'), 'an expense account'),
        'salary_payable': (('LIABILITY', 'EQUITY & LIABILITIES'), 'a liability account'),
        'tax_payable': (('LIABILITY', 'EQUITY & LIABILITIES'), 'a liability account'),
        'other_deductions_payable_default': (('LIABILITY', 'EQUITY & LIABILITIES'), 'a liability account'),
        # Both directions are real, so both are accepted. A company that collects from
        # salary first and settles with the caterer afterwards is holding the money, and
        # credits a liability. A company that pays the caterer up front and recovers the
        # money from salary afterwards is being repaid an advance, and credits that asset
        # down — which is how TCL books it (9073 Advance for Mess Fooding, carrying manual
        # entries reading "Adj. of Mess Fooding Advance from Salary of April-26 - DNCC").
        # Refusing the asset would refuse the only account such a company has for this.
        'mess_fooding_payable': (
            ('LIABILITY', 'EQUITY & LIABILITIES', 'ASSET'), 'a liability or asset account'),
        'employee_loan_receivable': (('ASSET',), 'an asset account'),
        'employee_advance': (('ASSET',), 'an asset account'),
        'default_cash_account': (('ASSET',), 'an asset account'),
        'loan_interest_income': (('REVENUE', 'INCOME'), 'an income account'),
        # Equity is the textbook home for an opening balance, but a company that runs its
        # migration through a suspense liability is doing the same thing under another name,
        # so both are accepted. What is refused is an asset — crediting bank or cash here
        # would claim the money left the business again, in this period.
        'employee_control_opening_balance': (
            ('EQUITY', 'EQUITY & LIABILITIES', 'LIABILITY'), 'an equity or liability account'),
    }

    def validate(self, attrs):
        errors = {}

        for field, (allowed, description) in self.ACCOUNT_TYPE_RULES.items():
            if field not in attrs:
                continue
            account = attrs.get(field)
            if account and account.account_type not in allowed:
                errors[field] = (
                    f"'{account.code} {account.name}' is a {account.account_type} account, "
                    f"but this role must be {description}."
                )

        # An account may not serve two roles whose balances have to be read apart. Loans and
        # advances are aged and recovered differently, and salary payable clears every month.
        # Compare against the saved values too, not just what this request sends — a partial
        # update that sets only employee_advance still has to be checked against the
        # salary_payable already on the record.
        distinct_roles = ('salary_payable', 'employee_loan_receivable', 'employee_advance')
        seen = {}
        for field in distinct_roles:
            if field in attrs:
                account = attrs[field]
            elif self.instance is not None:
                account = getattr(self.instance, field, None)
            else:
                account = None
            if not account:
                continue
            if account.pk in seen:
                errors[field] = (
                    f"'{account.code} {account.name}' is already mapped to "
                    f"'{seen[account.pk]}'. Salary payable, employee loans and employee "
                    "advances must use different control accounts, or their per-employee "
                    "balances cannot be told apart."
                )
            else:
                seen[account.pk] = field

        company = attrs.get('company') or getattr(self.instance, 'company', None)
        if company:
            # Every referenced object must belong to the same company. Without this an admin
            # could point payroll at another company's ledger through a stray id.
            for field in list(self.ACCOUNT_TYPE_RULES) + [
                'payroll_journal', 'disbursement_journal',
                'bank_payment_journal', 'cash_payment_journal', 'cheque_payment_journal',
            ]:
                obj = attrs.get(field)
                if obj is not None and getattr(obj, 'company_id', None) not in (None, company.id):
                    errors[field] = f"That {field.replace('_', ' ')} belongs to a different company."

            bank_account = attrs.get('default_payroll_bank_account')
            if bank_account is not None and bank_account.company_id not in (None, company.id):
                errors['default_payroll_bank_account'] = (
                    'That bank account belongs to a different company.'
                )

        if errors:
            raise serializers.ValidationError(errors)
        return attrs


_ALL_WRITABLE_FIELDS = [
    'payroll_journal', 'disbursement_journal',
    'bank_payment_journal', 'cash_payment_journal', 'cheque_payment_journal',
    'basic_salary_expense', 'allowance_expense_default', 'overtime_expense', 'bonus_expense',
    'salary_payable', 'tax_payable', 'other_deductions_payable_default', 'mess_fooding_payable',
    'employee_loan_receivable', 'employee_advance', 'loan_interest_income',
    'employee_control_opening_balance',
    'default_payroll_bank_account', 'default_cash_account',
]


class PayrollAccountingConfigCreateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = ['company'] + _ALL_WRITABLE_FIELDS


class PayrollAccountingConfigUpdateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    """Company is deliberately absent — a config cannot be moved between companies."""

    class Meta:
        model = PayrollAccountingConfig
        fields = _ALL_WRITABLE_FIELDS


# ── Grouped partial setters ──────────────────────────────────────────────────

_EXPENSE_FIELDS = [
    'payroll_journal',
    'basic_salary_expense', 'allowance_expense_default', 'overtime_expense', 'bonus_expense',
]
_LIABILITY_FIELDS = [
    'salary_payable', 'tax_payable', 'other_deductions_payable_default', 'mess_fooding_payable',
    'employee_loan_receivable', 'employee_advance', 'loan_interest_income',
    'employee_control_opening_balance',
]
_PAYMENT_FIELDS = [
    'disbursement_journal', 'bank_payment_journal', 'cash_payment_journal',
    'cheque_payment_journal', 'default_payroll_bank_account', 'default_cash_account',
]


class PayrollAccountingConfigExpenseCreateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = ['company'] + _EXPENSE_FIELDS


class PayrollAccountingConfigExpenseUpdateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = _EXPENSE_FIELDS


class PayrollAccountingConfigLiabilityCreateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = ['company'] + _LIABILITY_FIELDS


class PayrollAccountingConfigLiabilityUpdateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = _LIABILITY_FIELDS


class PayrollAccountingConfigPaymentCreateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = ['company'] + _PAYMENT_FIELDS


class PayrollAccountingConfigPaymentUpdateSerializer(_PayrollConfigValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = PayrollAccountingConfig
        fields = _PAYMENT_FIELDS
