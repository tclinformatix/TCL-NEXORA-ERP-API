import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

_ZERO = Decimal('0')


class OpeningStockStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class OpeningStock(models.Model):
    """
    One-time go-live load of initial on-hand quantities + values into AVAILABLE.
    On approval it writes `OPENING_STOCK` ledger rows and posts a balancing journal:
      Dr ItemCategory.inventory_account (per category)  / Cr equity_account (opening balance equity).
    Signatory-approved; reversible in case of a load error.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    opening_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='opening_stocks',
    )
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT, related_name='opening_stocks',
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stocks',
        help_text='Cost center tag for the GL lines (required before approval).',
    )
    # Balancing credit account for the opening entry (opening balance equity / suspense)
    equity_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stock_equity',
        help_text='Account credited to balance the opening inventory (required before approval).',
    )

    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=OpeningStockStatus.choices, default=OpeningStockStatus.DRAFT,
    )

    opening_date = models.DateField(null=False, blank=False)

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='approved_opening_stocks',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='rejected_opening_stocks',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stock_approvals',
    )
    opening_value_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    is_reversed = models.BooleanField(default=False)
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT, related_name='reversals',
    )

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_opening_stocks',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_opening_stocks',
    )

    class Meta:
        app_label = 'opening_stock'
        verbose_name = 'Opening Stock'
        verbose_name_plural = 'Opening Stocks'
        ordering = ['-created_at', '-opening_no']
        indexes = [
            models.Index(fields=['opening_no']),
            models.Index(fields=['status']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['warehouse']),
        ]

    def clean(self):
        errors = {}
        
        if self.opening_date and self.opening_date > timezone.now().date():
            errors['opening_date'] = 'Opening date cannot be in the future.'

        if self.status == OpeningStockStatus.APPROVED and not self.approved_by_id:
            errors['approved_by'] = 'Approved by must be set when approving.'
        if self.status == OpeningStockStatus.REJECTED:
            if not self.rejection_reason:
                errors['rejection_reason'] = 'A rejection reason is required when rejecting.'
            if not self.rejected_by_id:
                errors['rejected_by'] = 'Rejected by must be set when rejecting.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.opening_no:
            self.opening_no = self._generate_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_no(self):
        date_str = timezone.now().strftime('%y%m%d')
        short = 'TCL'
        if self.company_id:
            short = self.company.company_short_name or self.company.company_name or 'TCL'
        prefix = f'{short}-OPN-'
        last = OpeningStock.objects.filter(
            opening_no__startswith=prefix).order_by('-created_at').first()
        serial = 1
        if last:
            try:
                serial = int(last.opening_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Opening Stock: {self.opening_no} | {self.get_status_display()}"


class OpeningStockLineItem(models.Model):

    opening_stock = models.ForeignKey(
        OpeningStock, null=False, blank=False,
        on_delete=models.CASCADE, related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT, related_name='opening_stock_lines',
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Opening quantity, in the item base UoM (ledger unit).',
    )
    # UoM-of-entry — kept for audit when captured in a non-base unit; `quantity` is the
    # base-UoM result of the conversion.
    entered_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
    )
    entered_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stock_lines',
    )
    # Optional bin/location within the opening warehouse. NULL = default bucket.
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stock_lines',
    )
    # Batch/lot registered for this opening line (batch-tracked items). NULL otherwise.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='opening_stock_lines',
    )
    # Serial numbers registered (serial-tracked items); count must equal quantity.
    serial_numbers = models.JSONField(default=list, blank=True)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='created_opening_stock_lines',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='updated_opening_stock_lines',
    )

    class Meta:
        app_label = 'opening_stock'
        verbose_name = 'Opening Stock Line Item'
        verbose_name_plural = 'Opening Stock Line Items'
        ordering = ['opening_stock', 'line_no']
        unique_together = [['opening_stock', 'line_no']]
        indexes = [
            models.Index(fields=['opening_stock', 'line_no']),
            models.Index(fields=['item']),
        ]

    def clean(self):
        errors = {}
        if (self.quantity or _ZERO) <= _ZERO:
            errors['quantity'] = 'Opening quantity must be greater than zero.'
        if (self.unit_cost or _ZERO) <= _ZERO:
            errors['unit_cost'] = 'Opening unit cost must be greater than zero.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Line {self.line_no}: opening {self.quantity}"
