"""
Inventory ↔ GL Reconciliation models
====================================
The month-end control that proves the inventory line on the balance sheet is
supported by countable stock. Three concerns, three model groups:

  InventoryControlAccount      — which GL accounts ARE inventory control accounts.
  InventoryGLReconciliation    — the per-period, per-company signed-off document.
  InventoryReconciliationLine  — one named, drillable reconciling item.
  InventoryReconciliationAction— the remediation document a line was routed to.

The tie-out is deliberately THREE-way, not two:

    InventoryStockLedger ──(A)──► WarehouseStockBalance ──(B)──► GL control accounts
      (append-only truth)          (mutable cached state)         (financial truth)

Checking only leg B (the old analytics endpoint) tells you the numbers differ but
never which side is wrong. Leg A is where silent value drift accumulates.

Lifecycle mirrors accounting.bank_reconciliation.Reconciliation: build → explain →
route → approve → close, with reopen. A reconciliation NEVER posts a plug to make
the numbers agree; it explains the gap and links to the documents that fix it.
"""

import uuid
from decimal import Decimal

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

_ZERO = Decimal('0')

# Anything below this is rounding noise, not a variance worth reporting. Stored
# monetary decimals are 3 dp across the ERP, so half a minor unit is the floor.
MATERIALITY = Decimal('0.005')


class ReconciliationStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    CLOSED = 'CLOSED', 'Closed'
    REOPENED = 'REOPENED', 'Reopened'
    REJECTED = 'REJECTED', 'Rejected'


class VarianceBucket(models.TextChoices):
    """
    The named causes a gap can have, across BOTH legs of the tie-out.

    Leg B buckets (ledger vs GL) are evaluated in order and each removes its amount
    from `gross_variance`; whatever survives lands in RESIDUAL. Leg A buckets describe
    ledger-vs-balance drift instead — real findings, but they explain a different
    number, so they are never netted against the GL variance (see DIAGNOSTIC_BUCKETS).
    """
    # ── leg A: ledger vs balance cache ─────────────────────────────────────────
    LEDGER_VS_BALANCE = 'LEDGER_VS_BALANCE', 'Subledger drift (ledger ≠ balance)'
    ZERO_QTY_RESIDUAL = 'ZERO_QTY_RESIDUAL', 'Value held on zero-quantity balances'
    # ── leg B: ledger vs GL ────────────────────────────────────────────────────
    UNPOSTED_VOUCHER = 'UNPOSTED_VOUCHER', 'Stock moved, voucher not posted'
    STOCK_WITHOUT_VOUCHER = 'STOCK_WITHOUT_VOUCHER', 'Stock moved with no voucher'
    VOUCHER_WITHOUT_STOCK = 'VOUCHER_WITHOUT_STOCK', 'Posting to control account with no stock movement'
    OUT_OF_REGISTRY_ACCOUNT = 'OUT_OF_REGISTRY_ACCOUNT', 'Inventory postings on an unregistered account'
    PERIOD_CUTOFF = 'PERIOD_CUTOFF', 'Document and voucher in different periods'
    # ── context ────────────────────────────────────────────────────────────────
    NON_AVAILABLE_STATUS = 'NON_AVAILABLE_STATUS', 'Value held in QUARANTINE / REJECTED'
    RESIDUAL = 'RESIDUAL', 'Unexplained residual'


# Buckets that must NOT be netted against `gross_variance` (ledger − GL).
#
# LEDGER_VS_BALANCE and ZERO_QTY_RESIDUAL are genuine defects that need fixing, but
# they quantify ledger-vs-*balance* drift — a different comparison. Subtracting them
# from the GL variance would make the residual look smaller than it is, which is the
# precise failure this whole feature exists to prevent. NON_AVAILABLE_STATUS is a
# pure readability split of a figure that is legitimately in both sides already.
DIAGNOSTIC_BUCKETS = frozenset({
    VarianceBucket.LEDGER_VS_BALANCE,
    VarianceBucket.ZERO_QTY_RESIDUAL,
    VarianceBucket.NON_AVAILABLE_STATUS,
})

# Leg B buckets, in the order they are evaluated. Order matters: each bucket claims
# its source documents so a later bucket cannot count the same value twice.
GL_VARIANCE_BUCKETS = (
    VarianceBucket.UNPOSTED_VOUCHER,
    VarianceBucket.STOCK_WITHOUT_VOUCHER,
    VarianceBucket.PERIOD_CUTOFF,
    VarianceBucket.OUT_OF_REGISTRY_ACCOUNT,
    VarianceBucket.VOUCHER_WITHOUT_STOCK,
)


class RoutedDocumentType(models.TextChoices):
    STOCK_ADJUSTMENT = 'STOCK_ADJUSTMENT', 'Stock Adjustment (stock-side correction)'
    JOURNAL_ENTRY = 'JOURNAL_ENTRY', 'Journal Entry (GL-side correction)'
    # A voucher that already exists and simply has not been posted needs no new
    # document at all — raising one would double the entry. The action links to the
    # voucher so the user can go and post it.
    EXISTING_VOUCHER = 'EXISTING_VOUCHER', 'Post the existing voucher'


class InventoryControlAccount(models.Model):
    """
    The explicit declaration that a GL account IS an inventory control account.

    Without this registry the account set has to be derived from live
    `ItemCategory.inventory_account` values — so re-pointing a category's account
    makes every historical posting on the old account invisible to the reconciliation
    and opens a permanent, unexplainable gap. Registration is append-only in spirit:
    deactivate rather than delete, so history stays reachable.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='inventory_control_accounts',
    )
    account = models.ForeignKey(
        'accounting.Account', null=False, blank=False,
        on_delete=models.PROTECT, related_name='inventory_control_registrations',
    )

    is_active = models.BooleanField(
        default=True,
        help_text='Deactivate instead of deleting — historical postings stay reconcilable.',
    )
    auto_registered = models.BooleanField(
        default=False,
        help_text='Discovered by the seeding pass rather than declared by a user.',
    )
    notes = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='created_inventory_control_accounts',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_inventory_control_accounts',
    )

    class Meta:
        app_label = 'gl_reconciliation'
        verbose_name = 'Inventory Control Account'
        verbose_name_plural = 'Inventory Control Accounts'
        ordering = ['company', 'account']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'account'],
                name='uniq_inventory_control_account_per_company',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['account']),
        ]

    def __str__(self):
        state = 'active' if self.is_active else 'inactive'
        return f"{getattr(self.account, 'code', self.account_id)} [{state}]"


class InventoryGLReconciliation(models.Model):
    """
    One reconciliation of the inventory subledger against the GL control accounts,
    for one company and one fiscal period, frozen at `as_of_date`.

    The three figures are stored, not derived on read: once closed, this row is the
    audit artifact and must keep reporting the numbers that were signed off even
    after later stock movements change the live balances.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reconciliation_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='inventory_gl_reconciliations',
    )
    period = models.ForeignKey(
        'accounting.FiscalPeriod', null=False, blank=False,
        on_delete=models.PROTECT, related_name='inventory_gl_reconciliations',
    )
    as_of_date = models.DateField(
        null=False, blank=False,
        help_text='Cut-off. Both sides are rebuilt as at this date, so a closed period '
                  'keeps reconciling to the same figures forever.',
    )

    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=ReconciliationStatus.choices, default=ReconciliationStatus.DRAFT,
    )

    # ── the three-way figures, frozen at the last run ──────────────────────────
    ledger_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Σ signed InventoryStockLedger value up to as_of_date (leg A source).',
    )
    balance_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Σ WarehouseStockBalance.total_value (leg A target / leg B source).',
    )
    gl_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Σ (debit − credit) on registered control accounts, POSTED/REVERSED only.',
    )
    gross_variance = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='ledger_value − gl_value. The full gap to be explained.',
    )
    explained_total = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Σ of the leg-B reconciling lines (GL_VARIANCE_BUCKETS only).',
    )
    residual_variance = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='gross_variance − explained_total. Non-zero means something is wrong.',
    )
    subledger_drift = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='ledger_value − balance_value (leg A). Non-zero means the cached '
                  'balances no longer agree with the append-only ledger.',
    )

    last_run_at = models.DateTimeField(null=True, blank=True)

    # ── close-out ──────────────────────────────────────────────────────────────
    override_reason = models.TextField(
        null=True, blank=True,
        help_text='Required to close with a material residual — the auditor reads this.',
    )
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='approved_inventory_gl_reconciliations',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='rejected_inventory_gl_reconciliations',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='closed_inventory_gl_reconciliations',
    )
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopen_reason = models.TextField(null=True, blank=True)

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_inventory_gl_reconciliations',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_inventory_gl_reconciliations',
    )

    class Meta:
        app_label = 'gl_reconciliation'
        verbose_name = 'Inventory GL Reconciliation'
        verbose_name_plural = 'Inventory GL Reconciliations'
        ordering = ['-as_of_date', '-created_at']
        constraints = [
            # One live reconciliation per company+period. A rejected one may be
            # superseded, so it is excluded from the uniqueness rule.
            models.UniqueConstraint(
                fields=['company', 'period'],
                condition=~models.Q(status=ReconciliationStatus.REJECTED),
                name='uniq_live_inventory_reconciliation_per_period',
            ),
        ]
        indexes = [
            models.Index(fields=['reconciliation_no']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'as_of_date']),
            models.Index(fields=['period']),
        ]

    @property
    def is_reconciled(self):
        """
        True when nothing material survives EITHER leg. A clean GL residual on top of
        a drifting balance cache is not a reconciled position — the two sides only
        agreed because the cache happens to be wrong in a compensating way.
        """
        return (abs(self.residual_variance or _ZERO) < MATERIALITY
                and abs(self.subledger_drift or _ZERO) < MATERIALITY)

    @property
    def is_editable(self):
        return self.status in (
            ReconciliationStatus.DRAFT,
            ReconciliationStatus.IN_PROGRESS,
            ReconciliationStatus.REOPENED,
        )

    def clean(self):
        errors = {}
        if self.status == ReconciliationStatus.REJECTED and not self.rejection_reason:
            errors['rejection_reason'] = 'A rejection reason is required when rejecting.'
        if self.period_id and self.as_of_date:
            period = self.period
            if not (period.start_date <= self.as_of_date <= period.end_date):
                errors['as_of_date'] = (
                    f'As-of date {self.as_of_date} falls outside the reconciled period '
                    f'({period.start_date} … {period.end_date}).'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.reconciliation_no:
            self.reconciliation_no = self._generate_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_no(self):
        date_str = timezone.now().strftime('%y%m%d')
        short = 'TCL'
        if self.company_id:
            short = self.company.company_short_name or self.company.company_name or 'TCL'
        prefix = f'{short}-INVREC-'
        last = InventoryGLReconciliation.objects.filter(
            reconciliation_no__startswith=prefix).order_by('-created_at').first()
        serial = 1
        if last:
            try:
                serial = int(last.reconciliation_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Inventory GL Reconciliation: {self.reconciliation_no} [{self.get_status_display()}]"


class InventoryReconciliationLine(models.Model):
    """
    One reconciling item. `amount` is signed the same way as `gross_variance`
    (subledger − GL), so a line's amount is the portion of the gap it accounts for
    and the explained lines sum straight into `explained_total`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reconciliation = models.ForeignKey(
        InventoryGLReconciliation, null=False, blank=False,
        on_delete=models.CASCADE, related_name='lines',
    )
    bucket = models.CharField(
        max_length=40, null=False, blank=False, choices=VarianceBucket.choices,
    )
    description = models.TextField(null=False, blank=False)
    amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    # What the line points at — a GRN, a Material Issue, a JournalEntry, a balance row…
    source_content_type = models.ForeignKey(
        ContentType, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='inventory_reconciliation_lines',
    )
    source_id = models.CharField(max_length=64, null=True, blank=True)
    source_object = GenericForeignKey('source_content_type', 'source_id')

    # Dimensions, denormalised so the drill-down groups without extra joins.
    account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT, related_name='inventory_reconciliation_lines',
    )
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True,
        on_delete=models.PROTECT, related_name='inventory_reconciliation_lines',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=True, blank=True,
        on_delete=models.PROTECT, related_name='inventory_reconciliation_lines',
    )
    reference = models.CharField(
        max_length=120, null=True, blank=True,
        help_text='Human-readable document number of the source, for the drill-down table.',
    )
    document_date = models.DateField(null=True, blank=True)

    is_explained = models.BooleanField(
        default=True,
        help_text='False for the RESIDUAL line — it is the gap nothing accounts for.',
    )
    detail = models.JSONField(
        null=True, blank=True,
        help_text='Bucket-specific payload for the drill-down (per-side figures, statuses…).',
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'gl_reconciliation'
        verbose_name = 'Inventory Reconciliation Line'
        verbose_name_plural = 'Inventory Reconciliation Lines'
        ordering = ['reconciliation', 'bucket', '-amount']
        indexes = [
            models.Index(fields=['reconciliation', 'bucket']),
            models.Index(fields=['source_content_type', 'source_id']),
            models.Index(fields=['warehouse']),
        ]

    def __str__(self):
        return f"{self.get_bucket_display()}: {self.amount}"


class InventoryReconciliationAction(models.Model):
    """
    The audit trail for remediation: which document was raised to clear which line.

    This is the whole reason there is no plug button. A variance is cleared by a real,
    approvable document — a Stock Adjustment for stock-side drift, a Journal Entry for
    GL-side drift — and this row records that the reconciliation is what prompted it.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reconciliation = models.ForeignKey(
        InventoryGLReconciliation, null=False, blank=False,
        on_delete=models.CASCADE, related_name='actions',
    )
    line = models.ForeignKey(
        InventoryReconciliationLine, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='actions',
    )

    document_type = models.CharField(
        max_length=30, null=False, blank=False, choices=RoutedDocumentType.choices,
    )
    document_content_type = models.ForeignKey(
        ContentType, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='inventory_reconciliation_actions',
    )
    document_id = models.CharField(max_length=64, null=True, blank=True)
    document_object = GenericForeignKey('document_content_type', 'document_id')
    document_reference = models.CharField(max_length=120, null=True, blank=True)

    amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    notes = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='created_inventory_reconciliation_actions',
    )

    class Meta:
        app_label = 'gl_reconciliation'
        verbose_name = 'Inventory Reconciliation Action'
        verbose_name_plural = 'Inventory Reconciliation Actions'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['reconciliation']),
            models.Index(fields=['document_content_type', 'document_id']),
        ]

    def __str__(self):
        return f"{self.get_document_type_display()} → {self.document_reference or self.document_id}"
