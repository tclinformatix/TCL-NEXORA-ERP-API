import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

_ZERO = Decimal('0')


class StockAdjustmentStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class AdjustmentDirection(models.TextChoices):
    IN = 'IN', 'Write-on (increase stock)'
    OUT = 'OUT', 'Write-off (decrease stock)'


class StockAdjustmentReason(models.TextChoices):
    """
    Structured "why" behind an adjustment. Fixed codes (not per-company config) so that
    GL mapping and loss reporting stay comparable across companies.
    """
    THEFT = 'THEFT', 'Theft / Pilferage'
    DAMAGE = 'DAMAGE', 'Damage in Storage / Handling'
    EXPIRY = 'EXPIRY', 'Expired'
    SPOILAGE = 'SPOILAGE', 'Spoilage / Deterioration'
    SHRINKAGE = 'SHRINKAGE', 'Shrinkage / Evaporation'
    OBSOLESCENCE = 'OBSOLESCENCE', 'Obsolete / Written Down'
    COUNT_VARIANCE = 'COUNT_VARIANCE', 'Physical Count Variance'
    FOUND_STOCK = 'FOUND_STOCK', 'Found / Unrecorded Stock'
    REVALUATION = 'REVALUATION', 'Cost Revaluation'
    OTHER = 'OTHER', 'Other'


# Reasons that may only ever take stock OUT — a "theft" document that also writes stock
# on is an accounting nonsense, so the lifecycle guard splits them.
LOSS_REASONS = frozenset({
    StockAdjustmentReason.THEFT,
    StockAdjustmentReason.DAMAGE,
    StockAdjustmentReason.EXPIRY,
    StockAdjustmentReason.SPOILAGE,
    StockAdjustmentReason.SHRINKAGE,
    StockAdjustmentReason.OBSOLESCENCE,
})
# Reasons that may only ever bring stock IN.
GAIN_REASONS = frozenset({StockAdjustmentReason.FOUND_STOCK})
# Everything else (count variance, revaluation, other) legitimately mixes directions.


class StockAdjustment(models.Model):
    """
    Manual correction of on-hand AVAILABLE stock (damage, loss, found stock,
    revaluation, or a physical-count variance). Each line is a write-on (IN) or
    write-off (OUT). Posts Dr/Cr against ItemCategory.adjustment_account, cost-center
    tagged. Signatory-approved, mirroring the Material Issue lifecycle.
    """

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False,
    )
    adjustment_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_adjustments',
    )
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_adjustments',
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_adjustments',
        help_text='Cost center for the gain/loss posting (required before approval).',
    )

    # Optional link back to the physical count that produced this adjustment
    physical_count = models.ForeignKey(
        'PhysicalCount', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='adjustments',
    )

    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=StockAdjustmentStatus.choices, default=StockAdjustmentStatus.DRAFT,
    )

    adjustment_date = models.DateField(null=False, blank=False)
    reason_code = models.CharField(
        max_length=20, null=False, blank=False,
        choices=StockAdjustmentReason.choices, default=StockAdjustmentReason.OTHER,
        db_index=True,
        help_text='Structured loss/gain category. Drives GL routing and loss reporting; '
                  'the free-text narrative lives in `reason`.',
    )
    reason = models.TextField(
        null=False, blank=False,
        help_text='Narrative detail — the structured category is `reason_code`.',
    )

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='approved_stock_adjustments',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='rejected_stock_adjustments',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_adjustment_approvals',
    )
    adjustment_value_base = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Net value adjusted (IN − OUT) in base currency.',
    )

    is_reversed = models.BooleanField(default=False)
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT, related_name='reversals',
    )

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_stock_adjustments',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_stock_adjustments',
    )

    class Meta:
        app_label = 'stock_adjustment'
        verbose_name = 'Stock Adjustment'
        verbose_name_plural = 'Stock Adjustments'
        ordering = ['-created_at', '-adjustment_no']
        indexes = [
            models.Index(fields=['adjustment_no']),
            models.Index(fields=['status']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['warehouse']),
            models.Index(fields=['adjustment_date']),
            # Loss/shrinkage reporting axis: value lost per reason, per company, per period.
            models.Index(fields=['company', 'reason_code']),
        ]

    @property
    def is_loss_reason(self):
        return self.reason_code in LOSS_REASONS

    def clean(self):
        errors = {}
        if self.status == StockAdjustmentStatus.APPROVED and not self.approved_by_id:
            errors['approved_by'] = 'Approved by must be set when approving an adjustment.'
        if self.status == StockAdjustmentStatus.REJECTED:
            if not self.rejection_reason:
                errors['rejection_reason'] = 'A rejection reason is required when rejecting.'
            if not self.rejected_by_id:
                errors['rejected_by'] = 'Rejected by must be set when rejecting.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.adjustment_no:
            self.adjustment_no = self._generate_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_no(self):
        date_str = timezone.now().strftime('%y%m%d')
        short = 'TCL'
        if self.company_id:
            short = self.company.company_short_name or self.company.company_name or 'TCL'
        prefix = f'{short}-ADJ-'
        last = StockAdjustment.objects.filter(
            adjustment_no__startswith=prefix).order_by('-created_at').first()
        serial = 1
        if last:
            try:
                serial = int(last.adjustment_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Stock Adjustment: {self.adjustment_no} | Status: {self.get_status_display()}"


class StockAdjustmentLineItem(models.Model):

    stock_adjustment = models.ForeignKey(
        StockAdjustment, null=False, blank=False,
        on_delete=models.CASCADE, related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_adjustment_lines',
    )
    direction = models.CharField(
        max_length=3, null=False, blank=False, choices=AdjustmentDirection.choices,
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Quantity adjusted, in the item base UoM (ledger unit).',
    )
    # UoM-of-entry — kept for audit when captured in a non-base unit; `quantity` is the
    # base-UoM result of the conversion.
    entered_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
    )
    entered_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_adjustment_lines',
    )
    # Optional bin/location within the adjustment's warehouse. NULL = default bucket.
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_adjustment_lines',
    )
    # Batch/lot (batch-tracked items): registered on a write-on (IN), picked/FEFO on a
    # write-off (OUT). NULL for non-batch-tracked items.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_adjustment_lines',
    )
    # IN: entered cost of the stock being written on. OUT: snapshot of WAVG at approval.
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_stock_adjustment_lines',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_stock_adjustment_lines',
    )

    class Meta:
        app_label = 'stock_adjustment'
        verbose_name = 'Stock Adjustment Line Item'
        verbose_name_plural = 'Stock Adjustment Line Items'
        ordering = ['stock_adjustment', 'line_no']
        unique_together = [['stock_adjustment', 'line_no']]
        indexes = [
            models.Index(fields=['stock_adjustment', 'line_no']),
            models.Index(fields=['item']),
        ]

    def clean(self):
        errors = {}
        if (self.quantity or _ZERO) <= _ZERO:
            errors['quantity'] = 'Adjustment quantity must be greater than zero.'
        if self.direction == AdjustmentDirection.IN and (self.unit_cost or _ZERO) <= _ZERO:
            errors['unit_cost'] = 'A write-on (IN) line requires a unit cost greater than zero.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Line {self.line_no}: {self.get_direction_display()} {self.quantity}"


class StockAdjustmentReasonAccount(models.Model):
    """
    Per-company GL routing for a stock-adjustment reason code.

    When a mapping exists, the adjustment's gain/loss leg posts to `gl_account` instead of
    ItemCategory.adjustment_account — so Finance sees "Inventory Loss — Theft" separately
    from "Inventory Loss — Damage" in the trial balance. Unmapped reasons fall back to
    ItemCategory.adjustment_account, which is exactly today's behaviour, so nothing breaks
    for a company that never configures this.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_adjustment_reason_accounts',
    )
    reason_code = models.CharField(
        max_length=20, null=False, blank=False,
        choices=StockAdjustmentReason.choices,
    )
    gl_account = models.ForeignKey(
        'accounting.Account', null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_adjustment_reason_maps',
        help_text='Gain/loss account this reason posts to (replaces the item category '
                  'adjustment account for adjustments carrying this reason).',
    )
    is_active = models.BooleanField(
        default=True,
        help_text='Inactive mappings are ignored — the item category account is used instead.',
    )

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='created_stock_adjustment_reason_accounts',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_stock_adjustment_reason_accounts',
    )

    class Meta:
        app_label = 'stock_adjustment'
        verbose_name = 'Stock Adjustment Reason Account'
        verbose_name_plural = 'Stock Adjustment Reason Accounts'
        ordering = ['company', 'reason_code']
        unique_together = [['company', 'reason_code']]
        indexes = [
            models.Index(fields=['company', 'reason_code', 'is_active']),
        ]

    def __str__(self):
        return f"{self.get_reason_code_display()} → {self.gl_account}"


class PhysicalCount(models.Model):
    """
    Count sheet: snapshots system on-hand AVAILABLE quantities, records the counted
    quantities, computes per-line variance, and can spawn a DRAFT StockAdjustment for
    the non-zero variances. The count itself moves no stock (the adjustment does).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    count_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='physical_counts',
    )
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT, related_name='physical_counts',
    )

    STATUS = (
        ('DRAFT', 'Draft'),
        ('COUNTED', 'Counted'),
        ('ADJUSTED', 'Adjustment Generated'),
    )
    status = models.CharField(max_length=20, choices=STATUS, default='DRAFT')

    count_date = models.DateField(null=False, blank=False)
    counted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='physical_counts',
    )
    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_physical_counts',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_physical_counts',
    )

    class Meta:
        app_label = 'stock_adjustment'
        verbose_name = 'Physical Count'
        verbose_name_plural = 'Physical Counts'
        ordering = ['-created_at', '-count_no']
        indexes = [
            models.Index(fields=['count_no']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['warehouse']),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and not self.count_no:
            self.count_no = self._generate_no()
        super().save(*args, **kwargs)

    def _generate_no(self):
        date_str = timezone.now().strftime('%y%m%d')
        short = 'TCL'
        if self.company_id:
            short = self.company.company_short_name or self.company.company_name or 'TCL'
        prefix = f'{short}-PC-'
        last = PhysicalCount.objects.filter(
            count_no__startswith=prefix).order_by('-created_at').first()
        serial = 1
        if last:
            try:
                serial = int(last.count_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Physical Count: {self.count_no} | {self.get_status_display()}"


class PhysicalCountLineItem(models.Model):

    physical_count = models.ForeignKey(
        PhysicalCount, null=False, blank=False,
        on_delete=models.CASCADE, related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT, related_name='physical_count_lines',
    )
    system_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='On-hand AVAILABLE quantity snapshot at count time.',
    )
    counted_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Physically counted quantity.',
    )
    variance = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='counted − system (positive = write-on, negative = write-off).',
    )
    remarks = models.TextField(null=True, blank=True)

    class Meta:
        app_label = 'stock_adjustment'
        verbose_name = 'Physical Count Line Item'
        verbose_name_plural = 'Physical Count Line Items'
        ordering = ['physical_count', 'line_no']
        unique_together = [['physical_count', 'line_no']]
        indexes = [models.Index(fields=['physical_count', 'line_no'])]

    def __str__(self):
        return f"Line {self.line_no}: var {self.variance}"
