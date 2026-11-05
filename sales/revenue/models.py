"""
Revenue (R-02, R-03): revenue that is billed and earned in different periods.

DeferredRevenueSchedule
                  one invoice line billed for a service period (``service_start``–``service_end``).
                  Approving the invoice credits Deferred revenue; the schedule splits that value by
                  month, in proportion to the days of the period that fall in each month.
RevenueRun        a month-end posting run.
  DEFERRED_RELEASE  every schedule line due by the period end and not yet released:
                    Dr Deferred revenue / Cr Revenue, dated the period end.
  ACCRUAL           goods delivered but not invoiced by the period end, at the order's net price:
                    Dr Accrued revenue / Cr Revenue, dated the period end ...
  ACCRUAL_REVERSAL  ... and its mirror image, dated the next day, created by the same run so the
                    accrual never outlives the month (the real invoice books the revenue later).
"""
import uuid
from decimal import Decimal

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


def _money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, **kwargs)


class ScheduleStatus(models.TextChoices):
    ACTIVE = 'ACTIVE', 'Active'
    COMPLETED = 'COMPLETED', 'Fully released'
    CANCELLED = 'CANCELLED', 'Cancelled'


class DeferredRevenueSchedule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='deferred_schedules')
    invoice = models.ForeignKey('sales_invoice.SalesInvoice', on_delete=models.PROTECT,
                                related_name='deferred_schedules')
    invoice_line = models.OneToOneField('sales_invoice.SalesInvoiceLine', on_delete=models.PROTECT,
                                        related_name='deferred_schedule')
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT, related_name='+')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    deferred_account = models.ForeignKey('accounting.Account', on_delete=models.PROTECT, related_name='+')
    revenue_account = models.ForeignKey('accounting.Account', on_delete=models.PROTECT, related_name='+')
    service_start = models.DateField()
    service_end = models.DateField()
    total_amount = _money(help_text='Base currency: what the invoice credited to Deferred revenue.')
    released_amount = _money()
    status = models.CharField(max_length=10, choices=ScheduleStatus.choices, default=ScheduleStatus.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['service_start', 'created_at']
        indexes = [models.Index(fields=['company', 'status'])]

    @property
    def remaining_amount(self):
        return self.total_amount - self.released_amount


class DeferredRevenueLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(DeferredRevenueSchedule, on_delete=models.CASCADE, related_name='lines')
    line_no = models.PositiveIntegerField()
    period_start = models.DateField()
    period_end = models.DateField()
    amount = _money()
    run = models.ForeignKey('RevenueRun', null=True, blank=True, on_delete=models.SET_NULL,
                            related_name='deferred_lines')

    class Meta:
        ordering = ['schedule', 'line_no']
        indexes = [models.Index(fields=['period_end', 'run'])]


class RunType(models.TextChoices):
    DEFERRED_RELEASE = 'DEFERRED_RELEASE', 'Deferred revenue release'
    ACCRUAL = 'ACCRUAL', 'Revenue accrual (delivered, not invoiced)'
    ACCRUAL_REVERSAL = 'ACCRUAL_REVERSAL', 'Accrual reversal'


class RunStatus(models.TextChoices):
    POSTED = 'POSTED', 'Posted'
    REVERSED = 'REVERSED', 'Reversed'


class RevenueRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='revenue_runs')
    run_no = models.CharField(max_length=60, blank=True)
    run_type = models.CharField(max_length=20, choices=RunType.choices)
    period_end = models.DateField(help_text='The month end the run is for.')
    posting_date = models.DateField()
    reverses = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='auto_reversal', help_text='ACCRUAL_REVERSAL: the accrual it undoes.')
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.POSTED)
    total_amount = _money()
    journal_entry = models.ForeignKey('accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='+')
    notes = models.TextField(blank=True, default='')
    reverse_reason = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='+')
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-period_end', '-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'run_no'], name='uq_revenue_run_no')]
        indexes = [models.Index(fields=['company', 'run_type', 'period_end'])]

    def __str__(self):
        return self.run_no

    def save(self, *args, **kwargs):
        if not self.run_no:
            self.run_no = next_document_no(self.company, 'RR', self.posting_date)
        super().save(*args, **kwargs)


class AccrualLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(RevenueRun, on_delete=models.CASCADE, related_name='accrual_lines')
    sales_order_line = models.ForeignKey('sales_order.SalesOrderLine', on_delete=models.PROTECT, related_name='+')
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT, related_name='+')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    quantity = models.DecimalField(max_digits=18, decimal_places=3, help_text='Delivered, not invoiced.')
    unit_price = models.DecimalField(max_digits=18, decimal_places=6, help_text='Net, base currency.')
    amount = _money()
    revenue_account = models.ForeignKey('accounting.Account', on_delete=models.PROTECT, related_name='+')

    class Meta:
        ordering = ['run', 'customer', 'item']
