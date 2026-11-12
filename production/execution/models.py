"""
Production execution: what actually happens on a released order.

- ProductionIssue (ISSUE / RETURN): components leave stock into WIP (Dr WIP / Cr Inventory) at their
  moving-average cost, or unused ones come back at the order's average issued cost. A receipt creates
  and posts the ISSUE for backflushed components itself.
- OperationLog: hours and output on an operation. Conversion is absorbed into WIP at the work
  center's rate on the log date (Dr WIP / Cr absorbed labour, machine, overhead), booked to the work
  center's cost center so the month-end overhead true-up can compare it with actual spend.
- ProductionReceipt: outputs into stock at the order's standard (Dr inventory / Cr WIP), after the
  signatory chain approves it; optionally into QUARANTINE until QC releases it.
"""
import uuid
from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no
from system_manager.utils.model_utils import ModelSettings

ZERO = Decimal('0')


def _quantity(**kwargs):
    kwargs.setdefault('default', ZERO)
    return models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        validators=[MinValueValidator(ZERO)], **kwargs)


def _amount(**kwargs):
    kwargs.setdefault('default', ZERO)
    return models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=6, **kwargs)


class IssueKind(models.TextChoices):
    ISSUE = 'ISSUE', 'Issue to production'
    RETURN = 'RETURN', 'Return from production'


class IssueStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    POSTED = 'POSTED', 'Posted'
    CANCELLED = 'CANCELLED', 'Cancelled'


class ProductionIssue(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='production_issues')
    issue_no = models.CharField(max_length=50, blank=True)
    order = models.ForeignKey('production_order.ProductionOrder', on_delete=models.PROTECT, related_name='issues')
    kind = models.CharField(max_length=10, choices=IssueKind.choices, default=IssueKind.ISSUE)
    issue_date = models.DateField()
    warehouse = models.ForeignKey('warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=10, choices=IssueStatus.choices, default=IssueStatus.DRAFT)
    receipt = models.ForeignKey(
        'ProductionReceipt', null=True, blank=True, on_delete=models.PROTECT, related_name='backflush_issues',
        help_text='Set when a receipt backflushed these components.')
    total_value = _amount()
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    posted_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'Production Issue'
        ordering = ['-issue_date', '-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'issue_no'], name='uq_production_issue_no')]

    def __str__(self):
        return self.issue_no

    def save(self, *args, **kwargs):
        if not self.issue_no:
            self.issue_no = next_document_no(self.company, 'PIS' if self.kind == IssueKind.ISSUE else 'PRT',
                                             self.issue_date)
        super().save(*args, **kwargs)


class ProductionIssueLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    issue = models.ForeignKey(ProductionIssue, on_delete=models.CASCADE, related_name='lines')
    component = models.ForeignKey(
        'production_order.ProductionOrderComponent', on_delete=models.PROTECT, related_name='issue_lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    quantity = _quantity(help_text='Base unit.')
    bin = models.ForeignKey('warehouse_management.BinLocation', null=True, blank=True, on_delete=models.PROTECT,
                            related_name='+')
    batch = models.ForeignKey('inventory_management.Batch', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='+')
    serial_numbers = models.JSONField(default=list, blank=True)
    unit_cost = _amount()
    total_cost = _amount()
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['issue', 'position']


class LogStatus(models.TextChoices):
    POSTED = 'POSTED', 'Posted'
    CANCELLED = 'CANCELLED', 'Cancelled'


class OperationLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='operation_logs')
    log_no = models.CharField(max_length=50, blank=True)
    order = models.ForeignKey('production_order.ProductionOrder', on_delete=models.PROTECT,
                              related_name='operation_logs')
    operation = models.ForeignKey('production_order.ProductionOrderOperation', on_delete=models.PROTECT,
                                  related_name='logs')
    log_date = models.DateField()
    labour_hours = _quantity()
    machine_hours = _quantity()
    output_quantity = _quantity(help_text='Base unit of the main product.')
    rate_basis = models.CharField(max_length=10, blank=True, default='')
    labour_amount = _amount()
    machine_amount = _amount()
    overhead_amount = _amount()
    status = models.CharField(max_length=10, choices=LogStatus.choices, default=LogStatus.POSTED)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    cancel_reason = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'Operation Log'
        ordering = ['-log_date', '-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'log_no'], name='uq_operation_log_no')]

    def __str__(self):
        return self.log_no

    def save(self, *args, **kwargs):
        if not self.log_no:
            self.log_no = next_document_no(self.company, 'POL', self.log_date)
        super().save(*args, **kwargs)

    @property
    def total_amount(self):
        return self.labour_amount + self.machine_amount + self.overhead_amount


class ReceiptStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    POSTED = 'POSTED', 'Posted'
    CANCELLED = 'CANCELLED', 'Cancelled'


RECEIPT_EDITABLE = (ReceiptStatus.DRAFT, ReceiptStatus.REJECTED)


class QCState(models.TextChoices):
    NOT_REQUIRED = 'NOT_REQUIRED', 'Not required'
    PENDING = 'PENDING', 'Awaiting QC'
    RELEASED = 'RELEASED', 'Released'
    REJECTED = 'REJECTED', 'Rejected'


class ProductionReceipt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='production_receipts')
    receipt_no = models.CharField(max_length=50, blank=True)
    order = models.ForeignKey('production_order.ProductionOrder', on_delete=models.PROTECT, related_name='receipts')
    receipt_date = models.DateField()
    warehouse = models.ForeignKey('warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='+')
    qc_required = models.BooleanField(default=False, help_text='Outputs go to QUARANTINE until QC releases them.')
    status = models.CharField(max_length=20, choices=ReceiptStatus.choices, default=ReceiptStatus.DRAFT)
    total_value = _amount()
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    posted_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'Production Receipt'
        ordering = ['-receipt_date', '-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'receipt_no'], name='uq_production_receipt_no')]

    def __str__(self):
        return self.receipt_no

    def save(self, *args, **kwargs):
        if not self.receipt_no:
            self.receipt_no = next_document_no(self.company, 'PRC', self.receipt_date)
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in RECEIPT_EDITABLE


class ProductionReceiptLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt = models.ForeignKey(ProductionReceipt, on_delete=models.CASCADE, related_name='lines')
    output = models.ForeignKey(
        'production_order.ProductionOrderOutput', on_delete=models.PROTECT, related_name='receipt_lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    quantity = _quantity(help_text='Base unit.')
    unit_value = _amount(help_text='Standard per base unit (set at posting).')
    total_value = _amount()
    bin = models.ForeignKey('warehouse_management.BinLocation', null=True, blank=True, on_delete=models.PROTECT,
                            related_name='+')
    batch_number = models.CharField(max_length=100, blank=True, default='')
    manufacture_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    batch = models.ForeignKey('inventory_management.Batch', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='+')
    serial_numbers = models.JSONField(default=list, blank=True)
    qc_state = models.CharField(max_length=15, choices=QCState.choices, default=QCState.NOT_REQUIRED)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['receipt', 'position']
