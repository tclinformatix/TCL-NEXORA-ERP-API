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
    reason = models.TextField(
        null=False, blank=False,
        help_text='Why the adjustment is being made (damage, loss, count variance, …).',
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
        ]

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
