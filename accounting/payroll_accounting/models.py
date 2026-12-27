"""
Payroll / Loan / Advance accounting configuration.

HRM owns the payroll calculation; ERP owns the ledger. These models are the contract
between them — they say which GL account each payroll component lands in, which journal
carries the voucher, and which cost center the expense is charged to.

Two models:

* ``PayrollAccountingConfig``  — one per company. The account roles every posting needs,
  plus the fallbacks used when nothing more specific is mapped.
* ``PayrollComponentAccountMap`` — per-allowance-type / per-deduction-type account override,
  keyed on the HRM type id. Falls back to the config's ``*_default`` accounts.

Which cost center a payroll expense lands in is *not* configured here. It is tagged in one
place — ``cost_center.models.CostCenter``, via ``cost_center_location`` and
``is_payroll_default`` — and resolved by ``utils/config_resolver.py:build_cost_center_map``.
A ``PayrollEmployeeCostCenter`` below still exists for the individual employee a location
cannot answer for, but there is no second table mapping locations to centers; there used to
be one (``PayrollLocationCostCenterMap``), and the two could disagree about which centre a
location charged to.

Nothing here posts. The posting services in ``utils/`` read this configuration and the
resolvers in ``utils/config_resolver.py`` turn a missing value into a ValidationError that
names the field an admin has to fill in.
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot


# =============================================================================
# ENUMS
# =============================================================================

class PayrollComponentKind(models.TextChoices):
    """The HRM-side catalogues a component account can be mapped from."""
    ALLOWANCE = 'ALLOWANCE', 'Allowance'
    DEDUCTION = 'DEDUCTION', 'Deduction'
    TAX = 'TAX', 'Tax'
    BONUS = 'BONUS', 'Bonus'
    OVERTIME = 'OVERTIME', 'Overtime'


#: Sentinel ``component_ref_id`` HRM sends for a mess fooding deduction.
#:
#: Not a DeductionType id: a mess fooding charge is not built from one. HRM's payroll engine
#: emits it straight from the mess_fooding module's tables, so the line item carries no
#: deduction type and the deduction arrived here as an anonymous label. This is the agreed
#: name for it, and it has to match ``MESS_FOODING_REF_ID`` in HRM's
#: ``_utils_erp_accounting.utils_payroll_accounting`` exactly.
MESS_FOODING_REF_ID = 'MESS_FOODING'


# =============================================================================
# COMPANY CONFIGURATION
# =============================================================================

class PayrollAccountingConfig(models.Model):
    """
    One-per-company GL account + journal mapping for payroll, loan and advance postings.

    Two vouchers make up a payroll cycle:

      * **ACCRUAL** (on payroll approval) debits the expense accounts and credits
        ``salary_payable`` per employee, plus the tax / deduction / loan / advance
        control accounts. Posted to ``payroll_journal``.
      * **DISBURSEMENT** (on payment) debits ``salary_payable`` per employee and credits
        the bank or cash ledger. Salary vouchers use the journal selected for BANK, CASH,
        or CHEQUE, falling back to ``disbursement_journal`` when that method has no selection.

    Loan and advance disbursements debit ``employee_loan_receivable`` / ``employee_advance``
    and credit the same payment sources; their recovery is a credit inside the next ACCRUAL,
    not a separate voucher.

    Every account field is nullable so a company can be configured incrementally. A field
    that is still null when a posting needs it raises a ValidationError naming it — see
    ``utils/config_resolver.py``. Nothing is ever silently skipped.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.OneToOneField(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_accounting_config',
    )

    # ── Journals ─────────────────────────────────────────────────────────────
    payroll_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_accrual_journal_config',
        help_text='PAYROLL category journal carrying the monthly salary ACCRUAL voucher.',
    )
    disbursement_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_disbursement_journal_config',
        help_text=(
            'BANK / CASH category journal carrying salary, loan and advance DISBURSEMENT '
            'vouchers. Falls back to payroll_journal when unset.'
        ),
    )

    bank_payment_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payroll_bank_payment_journal_config',
        help_text='Voucher type for salary paid by bank transfer. Falls back to disbursement_journal.',
    )
    cash_payment_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payroll_cash_payment_journal_config',
        help_text='Voucher type for salary paid in cash. Falls back to disbursement_journal.',
    )
    cheque_payment_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payroll_cheque_payment_journal_config',
        help_text='Voucher type for salary paid by cheque. Falls back to disbursement_journal.',
    )
    employee_receipt_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payroll_employee_receipt_journal_config',
        help_text=(
            'Voucher type for money received from an employee, such as a loan settlement. '
            'Falls back to the treasury receipt journal, then to disbursement_journal.'
        ),
    )

    # ── Expense (debit side of the accrual) ──────────────────────────────────
    basic_salary_expense = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_basic_salary_expense_config',
        help_text='ROLE = BASIC SALARY, an EXPENSE. Debited with the sum of employee base salary.',
    )
    allowance_expense_default = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_allowance_expense_config',
        help_text=(
            'ROLE = ALLOWANCE EXPENSE, an EXPENSE. Fallback for any allowance type with no '
            'PayrollComponentAccountMap row of its own.'
        ),
    )
    overtime_expense = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_overtime_expense_config',
        help_text='ROLE = OVERTIME, an EXPENSE. Debited with the overtime portion of gross pay.',
    )
    bonus_expense = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_bonus_expense_config',
        help_text='ROLE = BONUS, an EXPENSE. Debited with the bonus portion of gross pay.',
    )

    # ── Liability / control (credit side of the accrual) ─────────────────────
    salary_payable = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_salary_payable_config',
        help_text=(
            'ROLE = SALARY PAYABLE, a LIABILITY. Credited per employee on accrual and debited '
            'per employee on disbursement, so it nets to zero once a run is fully paid. '
            'Carry a REQUIRED employee sub-ledger policy on this account.'
        ),
    )
    tax_payable = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_tax_payable_config',
        help_text='ROLE = PAYROLL TAX WITHHELD, a LIABILITY. Credited with employee tax deductions.',
    )
    other_deductions_payable_default = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_other_deductions_payable_config',
        help_text=(
            'ROLE = OTHER PAYROLL DEDUCTIONS, a LIABILITY. Fallback for any deduction type '
            'with no PayrollComponentAccountMap row of its own.'
        ),
    )
    mess_fooding_payable = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_mess_fooding_payable_config',
        help_text=(
            'ROLE = MESS FOODING COLLECTED, a LIABILITY or an ASSET. Credited with what '
            'payroll withheld for meals, per cost centre. Which type it is depends on the '
            'order the company does things in: collect from salary first and settle with '
            'the caterer later, and this is a liability holding the money; pay the caterer '
            'first and recover from salary later, and this is the advance being repaid, so '
            'the credit reduces an asset. Optional: left empty, mess fooding falls back to '
            'OTHER PAYROLL DEDUCTIONS, which is where it went before it had an account of '
            'its own — so an unconfigured company keeps posting rather than failing.'
        ),
    )

    # ── Employee control accounts (subsidiary-tagged) ────────────────────────
    employee_loan_receivable = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_employee_loan_config',
        help_text=(
            'ROLE = EMPLOYEE LOAN RECEIVABLE, an ASSET. Debited per employee on loan '
            'disbursement, credited per employee as payroll recovers the principal. '
            'Carry a REQUIRED employee sub-ledger policy on this account.'
        ),
    )
    employee_advance = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_employee_advance_config',
        help_text=(
            'ROLE = EMPLOYEE SALARY ADVANCE, an ASSET. Debited per employee on advance '
            'disbursement, credited per employee as payroll recovers it. '
            'Carry a REQUIRED employee sub-ledger policy on this account.'
        ),
    )

    # ── Income ───────────────────────────────────────────────────────────────
    loan_interest_income = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_loan_interest_income_config',
        help_text=(
            'ROLE = EMPLOYEE LOAN INTEREST, an INCOME. Credited with the interest portion of a '
            'loan recovery. Only used once HRM loan interest is enabled; a zero-interest loan '
            'never touches it.'
        ),
    )

    # ── Opening balances (bringing legacy employee debt onto the ledger) ─────
    employee_control_opening_balance = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_opening_balance_config',
        help_text=(
            'ROLE = OPENING BALANCE / SUSPENSE, an EQUITY or LIABILITY account. Credited when '
            'a loan or advance that was paid out before this module existed is brought onto '
            'the ledger, so the employee control account carries the debt payroll is about to '
            'recover. Never a bank or cash account: that money left the business in an earlier '
            'period and is already in the opening trial balance. Required only to run '
            'backfill_employee_opening_balances.'
        ),
    )

    # ── Payment sources (credit side of a disbursement) ──────────────────────
    default_payroll_bank_account = models.ForeignKey(
        'bank_management.BankAccount', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_default_bank_config',
        help_text=(
            'Bank account salaries are paid from when a disbursement does not name one. '
            'Its tagged_ledger_account is the GL account actually credited.'
        ),
    )
    default_cash_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payroll_default_cash_config',
        help_text=(
            'ROLE = CASH ON HAND, an ASSET. Credited for employees whose payment method is '
            'CASH. Required only if any employee is paid in cash.'
        ),
    )

    # ── Dimensions ───────────────────────────────────────────────────────────
    # There is deliberately NO company-wide default cost center. A catch-all would absorb
    # exactly the employees who need a human decision, and absorb them silently — the run
    # would post, and nobody would learn that a month of salary went somewhere arbitrary.
    # Unresolved employees are flagged instead, and assigned once, via
    # PayrollEmployeeCostCenter.

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Accounting Config'
        verbose_name_plural = 'Payroll Accounting Configs'

    def __str__(self):
        return f"Payroll Config: {getattr(self.company, 'company_name', 'N/A')}"


# =============================================================================
# COMPONENT → ACCOUNT MAPPING
# =============================================================================

class PayrollComponentAccountMap(models.Model):
    """
    Per-component GL account override, keyed on the HRM type id.

    ``PayrollLineItem`` in HRM carries real ``allowance_type`` / ``deduction_type`` foreign
    keys, so the accrual payload can send stable ids rather than the label-keyed JSON dicts
    on ``PayrollRecord``. That is what makes this table safe to key on ``component_ref_id``:
    renaming an allowance in HRM does not break its account mapping.

    Unmapped components fall back to ``PayrollAccountingConfig.allowance_expense_default`` /
    ``other_deductions_payable_default``, so this table is an optimisation for companies that
    want a granular chart of accounts, never a prerequisite for posting.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_component_maps',
    )

    component_kind = models.CharField(
        max_length=20, null=False, blank=False,
        choices=PayrollComponentKind.choices,
    )
    component_ref_id = models.CharField(
        max_length=64, null=False, blank=False,
        help_text='HRM AllowanceType / DeductionType primary key, as a string.',
    )
    component_label = models.CharField(
        max_length=255, null=True, blank=True,
        help_text='Denormalised HRM label, for the configuration UI only. Never matched on.',
    )

    account = models.ForeignKey(
        'accounting.Account', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_component_maps',
        help_text=(
            'EXPENSE account for ALLOWANCE / BONUS / OVERTIME kinds; LIABILITY account for '
            'DEDUCTION / TAX kinds.'
        ),
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Component Account Map'
        verbose_name_plural = 'Payroll Component Account Maps'
        ordering = ['company', 'component_kind', 'component_label']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'component_kind', 'component_ref_id'],
                name='uniq_payroll_component_map',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'component_kind']),
        ]

    def __str__(self):
        label = self.component_label or self.component_ref_id
        return f"{self.get_component_kind_display()}: {label} → {getattr(self.account, 'code', 'N/A')}"


# =============================================================================
# EMPLOYEE → COST CENTER ASSIGNMENT
# =============================================================================

class PayrollEmployeeCostCenter(models.Model):
    """
    The cost center an individual employee's payroll is charged to.

    Highest-priority answer in the resolution chain, and the one a human actually decided.
    It exists because location alone does not always produce an answer: an employee may work
    at a location with no cost center, at a location that has not synced, or at none at all.
    Those employees are **flagged when a payroll run is created** rather than absorbed by a
    default, because a default would hide the very case that needs deciding.

    The workflow this supports:

      1. Payroll run is created → ERP reports which employees have no cost center.
      2. The user assigns one to each (individually or in bulk).
      3. The assignment persists, so the same employee is never asked about again.
      4. It stays editable — a transfer or a reorganisation changes where someone is charged.

    Because step 3 is the point, an assignment is not scoped to a pay period or a run. It is
    a standing fact about the employee until someone changes it. Historical vouchers are
    unaffected by a later edit: a JournalLine stores its cost center at posting time.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_employee_cost_centers',
    )
    employee = models.ForeignKey(
        'snapshot.EmployeeModelSnapshot', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_cost_center_assignments',
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payroll_employee_assignments',
    )

    # Why the assignment was needed, captured when it was created. Purely informational,
    # but it is what lets someone later ask "why does this person have an override?".
    ASSIGNMENT_REASONS = (
        ('NO_COST_CENTER', 'Working location has no cost center'),
        ('LOCATION_NOT_SYNCED', 'Working location not synced to ERP'),
        ('NO_LOCATION', 'Employee has no working location'),
        ('MANUAL_OVERRIDE', 'Manually overridden'),
    )
    assignment_reason = models.CharField(
        max_length=30, choices=ASSIGNMENT_REASONS, default='MANUAL_OVERRIDE',
    )

    is_active = models.BooleanField(
        default=True,
        help_text=(
            'Deactivate to fall back to location-based resolution. The employee will be '
            'flagged again if the location still resolves to nothing.'
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Employee Cost Center'
        verbose_name_plural = 'Payroll Employee Cost Centers'
        ordering = ['company', 'employee']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'employee'],
                name='uniq_payroll_employee_cost_center',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'is_active']),
        ]

    def __str__(self):
        return (
            f"{getattr(self.employee, 'employee_full_name', self.employee_id)} → "
            f"{getattr(self.cost_center, 'cost_center_name', 'N/A')}"
        )


class HRMVoucherSourceLink(models.Model):
    """
    Where an HRM-raised voucher came from, so ERP can link back to it.

    Every other module tags its vouchers with ``JournalEntry.external_model_content_type``
    plus the source pk, and ``source_link_resolver`` turns that into a click-through
    descriptor. Payroll cannot: the payroll run, the loan and the advance all live in HRM
    and have no ERP row for a ContentType to point at. The result was that the four payroll
    voucher kinds were the only ones in the system whose "Source Document" panel was always
    empty — the origin was recorded in ``external_id`` and readable by a person, but not by
    the resolver.

    So the link is stored explicitly, in the same shape ``asset_management.AssetGLLink``
    uses for the same reason: one row per voucher naming what raised it.

    ``hrm_parent_id`` is the part that makes the link useful rather than merely present. A
    loan disbursement voucher keys on the *disbursement's* id, but a disbursement has no
    page of its own — the thing a reader wants to open is the loan. So the parent is carried
    alongside, and the route points at it.
    """

    SOURCE_PAYROLL_ACCRUAL = 'PAYROLL_ACCRUAL'
    SOURCE_PAYROLL_DISB = 'PAYROLL_DISB'
    SOURCE_EMP_LOAN_DISB = 'EMP_LOAN_DISB'
    SOURCE_EMP_ADV_DISB = 'EMP_ADV_DISB'
    SOURCE_BANK_ADVICE = 'BANK_ADVICE'

    # Legacy debt brought onto the ledger. Present on rows written by
    # ``posting_support.post_employee_control_opening`` since that service shipped, but
    # missing from these choices until now — so admin and any ``full_clean`` path flagged
    # perfectly valid rows as invalid.
    SOURCE_EMP_LOAN_OPENING = 'EMP_LOAN_OPENING'
    SOURCE_EMP_ADV_OPENING = 'EMP_ADV_OPENING'
    # One payroll record moved to its corrected salary location after the run accrued:
    # the voucher that moves that employee's lines between cost centres.
    SOURCE_PAYROLL_CC_RECLASS = 'PAYROLL_CC_RECLASS'
    # An employee paid a loan back outside payroll: money in, one voucher per payment.
    SOURCE_EMP_LOAN_SETTLE = 'EMP_LOAN_SETTLE'

    SOURCE_TYPE_CHOICES = [
        (SOURCE_PAYROLL_ACCRUAL, 'Payroll Accrual'),
        (SOURCE_PAYROLL_DISB, 'Payroll Disbursement'),
        (SOURCE_EMP_LOAN_DISB, 'Employee Loan Disbursement'),
        (SOURCE_EMP_ADV_DISB, 'Employee Advance Disbursement'),
        (SOURCE_EMP_LOAN_OPENING, 'Employee Loan Opening Balance'),
        (SOURCE_EMP_ADV_OPENING, 'Employee Advance Opening Balance'),
        (SOURCE_BANK_ADVICE, 'Bank Advice'),
        (SOURCE_PAYROLL_CC_RECLASS, 'Payroll Cost Centre Reclass'),
        (SOURCE_EMP_LOAN_SETTLE, 'Employee Loan Settlement'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    journal_entry = models.OneToOneField(
        'accounting.JournalEntry',
        on_delete=models.CASCADE,
        related_name='hrm_source_link',
        help_text='The voucher this link describes.',
    )
    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='hrm_voucher_source_links',
    )

    source_type = models.CharField(max_length=30, choices=SOURCE_TYPE_CHOICES, db_index=True)

    # The HRM object the voucher was raised for — a payroll run, a loan disbursement.
    hrm_object_id = models.CharField(max_length=64, db_index=True)
    # The HRM object a reader should be sent to, when that is not the same thing. Blank for
    # a payroll accrual, where the run is both.
    hrm_parent_id = models.CharField(max_length=64, blank=True, default='')

    # What to show on the link. Stored rather than derived because the source is in another
    # service: resolving it would mean a network call from a serializer.
    label = models.CharField(max_length=255, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'HRM Voucher Source Link'
        verbose_name_plural = 'HRM Voucher Source Links'
        indexes = [
            models.Index(fields=['company', 'source_type']),
            models.Index(fields=['source_type', 'hrm_object_id']),
            models.Index(fields=['source_type', 'hrm_parent_id']),
        ]

    def __str__(self):
        return f"{self.source_type}:{self.hrm_object_id} -> {self.journal_entry_id}"

    @property
    def route_id(self):
        """The id the frontend route should address — the parent where there is one."""
        return self.hrm_parent_id or self.hrm_object_id


class HRMVoucherDocumentLink(models.Model):
    """
    Every HRM document that a voucher covers — one row per document, many per voucher.

    ``HRMVoucherSourceLink`` above answers "what raised this voucher" and is deliberately
    one-to-one: a voucher has a single origin. That was enough while every payroll voucher
    covered exactly one HRM object, which stopped being true the moment the opening-balance
    backfill and the batch disbursements started folding hundreds of loans into a single
    entry. A consolidated voucher has one origin *and* several hundred documents, and the
    two are not the same question.

    So this table answers the second one. It exists for two reasons, and the second is the
    load-bearing one:

    1. **Readability.** The voucher's Related Documents panel can list every loan, advance
       or payroll record behind it, each a link back into HRM — otherwise a consolidated
       voucher is an opaque wall of employee-tagged lines.

    2. **It is the double-post guard.** A per-object voucher was protected by
       ``JournalEntry.external_id``: the key *was* the object id, so a second voucher for the
       same loan could not be created. A consolidated voucher keys on a batch hash instead,
       which protects the batch but says nothing about its members — two overlapping batches
       would each post happily and debit the same loan twice. Before building any batch
       voucher the posting service asserts that no member already carries a **live** link
       (one whose voucher is neither ARCHIVED nor REVERSED), and drops the ones that do.
       That check is what makes the guarantee hold; see
       ``posting_support.filter_unlinked_items``.

    Not enforced as a database unique constraint, deliberately: a loan legitimately holds
    several links over its life — one reversed, one live — and the rule is "at most one
    live", which a plain unique index cannot express across the join to the voucher's status.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    journal_entry = models.ForeignKey(
        'accounting.JournalEntry',
        on_delete=models.CASCADE,
        related_name='hrm_document_links',
        help_text='The voucher this document is covered by.',
    )
    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='hrm_voucher_document_links',
    )

    source_type = models.CharField(
        max_length=30,
        choices=HRMVoucherSourceLink.SOURCE_TYPE_CHOICES,
        db_index=True,
    )

    # The HRM object covered — a loan, an advance, a disbursement, a payroll record.
    hrm_object_id = models.CharField(max_length=64, db_index=True)
    # Where a reader should be sent when that is not the object itself. A disbursement has
    # no page of its own; the loan behind it does.
    hrm_parent_id = models.CharField(max_length=64, blank=True, default='')

    employee_id = models.CharField(max_length=64, blank=True, default='')
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    # Stored rather than derived: the source lives in another service, so resolving it from
    # a serializer would mean a network call per row.
    label = models.CharField(max_length=255, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'HRM Voucher Document Link'
        verbose_name_plural = 'HRM Voucher Document Links'
        indexes = [
            models.Index(fields=['source_type', 'hrm_object_id']),
            models.Index(fields=['journal_entry', 'source_type']),
            models.Index(fields=['company', 'source_type']),
            models.Index(fields=['source_type', 'hrm_parent_id']),
        ]
        ordering = ['employee_id', 'created_at']

    def __str__(self):
        return f"{self.source_type}:{self.hrm_object_id} on {self.journal_entry_id}"

    @property
    def route_id(self):
        """The id the frontend route should address — the parent where there is one."""
        return self.hrm_parent_id or self.hrm_object_id
