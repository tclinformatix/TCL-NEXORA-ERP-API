import uuid
from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator

from accounting.models import Account, Journal, Currency
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity


# =============================================================================
# ENUMS
# =============================================================================

class BankStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class BankAccountStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    DORMANT = "DORMANT", "Dormant"
    FROZEN = "FROZEN", "Frozen"
    CLOSED = "CLOSED", "Closed"


# =============================================================================
# BANK MASTER
# =============================================================================

class Bank(models.Model):
    id = models.UUIDField(null=False, blank=False, default=uuid.uuid4, primary_key=True)
    company = models.ForeignKey(CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT)

    name = models.CharField(null=False, blank=False, max_length=200)
    short_name = models.CharField(null=False, blank=False, max_length=100)

    # Master attributes (Module 1)
    swift_code = models.CharField(max_length=20, blank=True, default="")
    country = models.CharField(max_length=80, blank=True, default="")
    address = models.TextField(blank=True, default="")
    contact_information = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=BankStatus.choices, default=BankStatus.ACTIVE)

    is_active = models.BooleanField(null=False, blank=False, default=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=False, blank=False, on_delete=models.PROTECT)

    class Meta:
        verbose_name = 'Bank'
        verbose_name_plural = 'Banks'
        ordering = ['-created_at']

    def __str__(self):
        return f"Bank: {self.name} | Company: {self.company.company_name}"


class BankBranch(models.Model):
    id = models.UUIDField(null=False, blank=False, default=uuid.uuid4, primary_key=True)
    bank = models.ForeignKey(Bank, null=False, blank=False, on_delete=models.PROTECT, related_name='branches')

    branch_code = models.CharField(max_length=30, blank=True, default="")
    branch_name = models.CharField(max_length=150, null=False, blank=False)
    bank_routing = models.CharField(max_length=30, blank=True, default="")
    address = models.TextField(blank=True, default="")
    contact_information = models.TextField(blank=True, default="")

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Bank Branch'
        verbose_name_plural = 'Bank Branches'
        ordering = ['bank', 'branch_name']
        unique_together = ('bank', 'branch_code')

    def __str__(self):
        return f"{self.bank.name} - {self.branch_name} ({self.branch_code})"


class BankAccount(models.Model):

    ACCOUNT_TYPE_CHOICES = (
        ('current_account', 'Current Account'),
        ('checking_account', 'Checking Account'),
        ('savings_account', 'Savings Account'),
        ('salary_account', 'Salary Account'),
        ('payroll_account', 'Payroll Account'),
        ('project_account', 'Project Account'),
        ('escrow_account', 'Escrow Account'),
        ('foreign_currency_account', 'Foreign Currency Account'),
        ('loan_account', 'Loan Account'),
        ('fdr_account', 'FDR Account'),
        ('merchant_account', 'Merchant Account'),
        ('awca', 'Al-Wadeeah Current Account (AWCA)'),
        ('snd', 'Special/Short Notice Deposit Account (SND)'),
    )

    id = models.UUIDField(null=False, blank=False, default=uuid.uuid4, primary_key=True)
    bank = models.ForeignKey(Bank, null=False, blank=False, on_delete=models.PROTECT)
    # Denormalised company FK for fast scoping (populated from bank in save()).
    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True, on_delete=models.PROTECT,
        related_name='bank_accounts',
    )
    branch = models.ForeignKey(BankBranch, null=True, blank=True, on_delete=models.PROTECT, related_name='accounts')
    tagged_ledger_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT)
    currency = models.ForeignKey(Currency, null=True, blank=True, on_delete=models.PROTECT, related_name='bank_accounts')

    branch_name = models.CharField(null=False, blank=False, max_length=100)
    account_number = models.CharField(null=False, blank=False, max_length=35)
    account_name = models.CharField(max_length=150, blank=True, default="")
    iban = models.CharField(max_length=40, blank=True, default="")
    account_type = models.CharField(choices=ACCOUNT_TYPE_CHOICES, null=False, blank=False, default='current_account')

    address = models.TextField(null=False, blank=False)
    city = models.CharField(null=False, blank=False, max_length=50)
    zip_code = models.CharField(null=False, blank=False, max_length=50)

    opening_date = models.DateField(null=True, blank=True)
    closing_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=BankAccountStatus.choices, default=BankAccountStatus.ACTIVE)
    last_reconciled_at = models.DateTimeField(null=True, blank=True)

    is_active = models.BooleanField(null=False, blank=False, default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=False, blank=False, on_delete=models.PROTECT)

    class Meta:
        verbose_name = 'Bank Account'
        verbose_name_plural = 'Bank Accounts'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['tagged_ledger_account']),
        ]

    def validate(self):
        if not self.tagged_ledger_account:
            raise ValidationError("Bank account must be tagged with an Account in Chart of Accounts.")
        if self.tagged_ledger_account and self.tagged_ledger_account.account_type != 'ASSET':
            raise ValidationError("Tagged ledger account must be an ASSET (cash/bank) account.")

    def save(self, *args, **kwargs):
        # Keep denormalised company in sync with the parent bank.
        if self.bank_id and not self.company_id:
            self.company = self.bank.company
        # When a registered branch is linked, derive the branch name from it
        # (a free-text branch_name is only used when no branch FK is selected).
        if self.branch_id:
            self.branch_name = self.branch.branch_name
        self.validate()
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.bank.name}: {self.get_account_type_display()} - {self.account_number} - "
            f"Branch: {self.branch_name} | Company: {self.bank.company.company_name}"
        )


class BankAccountStatusHistory(models.Model):
    bank_account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=20, choices=BankAccountStatus.choices)
    to_status = models.CharField(max_length=20, choices=BankAccountStatus.choices)
    action_note = models.TextField(blank=True, default="")
    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=['bank_account', 'acted_at'])]
        ordering = ['-acted_at']

    def __str__(self):
        return f"{self.bank_account_id}: {self.from_status} -> {self.to_status}"


# =============================================================================
# TREASURY ACCOUNTING CONFIG (one per company) — drives auto-posting
# =============================================================================

class TreasuryAccountingConfig(models.Model):
    """Per-company GL account + journal mapping for bank/treasury auto-postings."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.OneToOneField(
        CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT,
        related_name='treasury_accounting_config',
    )

    # Journals (BANK / CASH category)
    bank_journal = models.ForeignKey(
        Journal, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_bank_journal',
        help_text='Journal used for generic bank transactions.',
    )
    payment_journal = models.ForeignKey(
        Journal, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_payment_journal',
        help_text='Journal used for outbound payments.',
    )
    receipt_journal = models.ForeignKey(
        Journal, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_receipt_journal',
        help_text='Journal used for inbound receipts.',
    )

    # P&L / clearing accounts
    bank_charge_expense = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_bank_charge')
    interest_income = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_interest_income')
    interest_expense = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_interest_expense')
    fx_realized_gain = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_fx_realized_gain')
    fx_realized_loss = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_fx_realized_loss')
    fx_unrealized_gain = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_fx_unrealized_gain')
    fx_unrealized_loss = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_fx_unrealized_loss')
    cash_in_transit = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_cash_in_transit',
        help_text='Clearing account used as the intermediate leg of inter-account transfers.')
    round_off = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_round_off')

    # Control accounts (fallbacks when a source document doesn't supply one)
    default_ar_control = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_ar_control')
    default_ap_control = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_ap_control')
    customer_advance_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_customer_advance')
    security_deposit_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_security_deposit')

    # Cheque two-stage clearing accounts
    cheques_in_hand_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_cheques_in_hand',
        help_text='ASSET: incoming cheques received but not yet cleared (undeposited / in clearing).')
    # DEPRECATED: outgoing cheques now use the direct method (Bank credited at issue; outstanding
    # cheques are a bank-reconciliation item, not a GL balance). Retained only to clear cheques
    # issued before the cutover (see ChequePostingService._legacy_clear_outgoing). Do not wire
    # this into new postings or the config UI; drop the column once no legacy cheques remain.
    outstanding_cheques_clearing = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_outstanding_cheques',
        help_text='LIABILITY: outgoing cheques issued but not yet cleared by the bank.')
    cheque_bounce_fee_expense = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_cheque_bounce_fee',
        help_text='Expense account for cheque bounce/return fees (falls back to bank_charge_expense).')

    # Default analysis dimension required on every journal line
    default_cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_default_cc')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Treasury Accounting Config'
        verbose_name_plural = 'Treasury Accounting Configs'

    def __str__(self):
        return f"Treasury Config: {getattr(self.company, 'company_name', 'N/A')}"


# =============================================================================
# BANK TRANSACTION ENGINE (Module 2)
# =============================================================================

class BankTransactionType(models.TextChoices):
    DEPOSIT = "DEPOSIT", "Deposit"
    WITHDRAWAL = "WITHDRAWAL", "Withdrawal"
    TRANSFER_OUT = "TRANSFER_OUT", "Transfer Out"
    TRANSFER_IN = "TRANSFER_IN", "Transfer In"
    BANK_CHARGE = "BANK_CHARGE", "Bank Charge"
    INTEREST_INCOME = "INTEREST_INCOME", "Interest Income"
    INTEREST_EXPENSE = "INTEREST_EXPENSE", "Interest Expense"
    ADJUSTMENT = "ADJUSTMENT", "Adjustment"
    LOAN_PAYMENT = "LOAN_PAYMENT", "Loan Payment"
    LOAN_DISBURSEMENT = "LOAN_DISBURSEMENT", "Loan Disbursement"


class BankTransactionDirection(models.TextChoices):
    DEBIT = "DEBIT", "Debit (money into bank)"
    CREDIT = "CREDIT", "Credit (money out of bank)"


class BankTransactionStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    POSTED = "POSTED", "Posted"
    REVERSED = "REVERSED", "Reversed"
    CANCELLED = "CANCELLED", "Cancelled"


class BankTransaction(models.Model):
    """Generic, ledger-posting cash movement behind every bank event."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT,
        related_name='bank_transactions',
    )
    bank_account = models.ForeignKey(
        BankAccount, null=False, blank=False, on_delete=models.PROTECT, related_name='transactions')

    txn_no = models.CharField(max_length=50, unique=True, blank=True)
    txn_type = models.CharField(max_length=20, choices=BankTransactionType.choices)
    direction = models.CharField(max_length=10, choices=BankTransactionDirection.choices)

    txn_date = models.DateField(db_index=True)
    value_date = models.DateField(null=True, blank=True)

    amount = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='bank_transactions')
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("1"))
    base_amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))

    # The non-bank leg of the entry.
    counterparty_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='bank_txn_counterparty')
    subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, null=True, blank=True, on_delete=models.PROTECT, related_name='bank_transactions')
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='bank_transactions')

    narration = models.TextField(blank=True, default="")
    reference = models.CharField(max_length=255, blank=True, default="")

    status = models.CharField(max_length=15, choices=BankTransactionStatus.choices,
                              default=BankTransactionStatus.DRAFT, db_index=True)

    # Posting + reversal linkage
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT,
        related_name='bank_transactions')
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='reversals')

    # Generic link back to the source document (Payment/Receipt/Cheque/ReconLine)
    source_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='bank_txn_sources')
    source_object_id = models.CharField(max_length=255, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_bank_txns')
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Bank Transaction'
        verbose_name_plural = 'Bank Transactions'
        ordering = ['-txn_date', '-created_at']
        indexes = [
            models.Index(fields=['company', 'bank_account', 'status']),
            models.Index(fields=['company', 'txn_type']),
            models.Index(fields=['txn_no']),
        ]

    def __str__(self):
        return f"{self.txn_no or '(draft)'} | {self.txn_type} | {self.amount} | {self.status}"

    def _generate_txn_no(self):
        short = 'TXN'
        try:
            short = (self.company.company_short_name or self.company.company_name or 'TXN')[:6].upper()
        except Exception:
            pass
        from django.utils import timezone
        date_str = timezone.now().strftime('%y%m%d')
        prefix = f"{short}-BTX-{date_str}-"
        last = BankTransaction.objects.filter(txn_no__startswith=prefix).order_by('-txn_no').first()
        serial = int(last.txn_no.rsplit('-', 1)[-1]) + 1 if last else 1
        return f"{prefix}{serial:05d}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.txn_no:
            self.txn_no = self._generate_txn_no()
        if not self.base_amount or self.base_amount == 0:
            self.base_amount = (self.amount or Decimal("0")) * (self.fx_rate or Decimal("1"))
        super().save(*args, **kwargs)


class BankTransferPair(models.Model):
    """Links the TRANSFER_OUT and TRANSFER_IN legs of an inter-account transfer."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    out_txn = models.OneToOneField(
        BankTransaction, on_delete=models.CASCADE, related_name='transfer_pair_out')
    in_txn = models.OneToOneField(
        BankTransaction, on_delete=models.CASCADE, related_name='transfer_pair_in')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Transfer {self.out_txn_id} -> {self.in_txn_id}"


class BankTransactionStatusHistory(models.Model):
    transaction = models.ForeignKey(BankTransaction, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=15, choices=BankTransactionStatus.choices)
    to_status = models.CharField(max_length=15, choices=BankTransactionStatus.choices)
    action_note = models.TextField(blank=True, default="")
    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=['transaction', 'acted_at'])]
        ordering = ['-acted_at']

    def __str__(self):
        return f"{self.transaction_id}: {self.from_status} -> {self.to_status}"
