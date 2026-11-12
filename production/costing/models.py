"""
The cost sheet an order is closed on: actual WIP against the standard for what was received, and the
residual moved to the production variance account.

    residual WIP = material usage + material price + conversion + yield
      material usage = Σ (actual qty − standard qty for the output received) × standard unit cost
      material price = Σ actual value − actual qty × standard unit cost
      conversion     = absorbed − standard conversion for the output received
      yield          = what is left: co-/by-products received off their standard mix (and rounding)

A positive residual (more cost than standard) is an adverse variance: Dr variance / Cr WIP.

Every close writes a new sheet (it is the document its variance voucher belongs to); reopening marks
the sheet reopened and reverses its voucher, so an order's sheets are its close history.
"""
import uuid
from decimal import Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.model_utils import ModelSettings

ZERO = Decimal('0')


def _amount():
    return models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=6, default=ZERO)


class ProductionCostSheet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        'production_order.ProductionOrder', on_delete=models.PROTECT, related_name='cost_sheets')
    received_fraction = models.DecimalField(max_digits=12, decimal_places=6, default=ZERO,
                                            help_text='Main product received ÷ planned.')
    actual_material = _amount()
    actual_conversion = _amount()
    received_value = _amount()
    std_material = _amount()
    std_conversion = _amount()
    material_usage_variance = _amount()
    material_price_variance = _amount()
    conversion_variance = _amount()
    yield_variance = _amount()
    total_variance = _amount()
    breakdown = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder,
                                 help_text='Per component / operation detail at close.')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    reopened_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Production Cost Sheet'
        ordering = ['-closed_at']

    def __str__(self):
        return f'Cost sheet {self.order}'


# ── M-10 period overhead true-up ────────────────────────────────────────────────────────────────

class AbsorptionKind(models.TextChoices):
    LABOUR = 'LABOUR', 'Labour'
    MACHINE = 'MACHINE', 'Machine'
    OVERHEAD = 'OVERHEAD', 'Overhead'


class TrueUpStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    POSTED = 'POSTED', 'Posted'
    CANCELLED = 'CANCELLED', 'Cancelled'


TRUE_UP_EDITABLE = (TrueUpStatus.DRAFT, TrueUpStatus.REJECTED)
TRUE_UP_LIVE = (TrueUpStatus.DRAFT, TrueUpStatus.PENDING_APPROVAL, TrueUpStatus.REJECTED, TrueUpStatus.POSTED)


class OverheadTrueUpRun(models.Model):
    """
    One fiscal period's comparison, per plant cost center and kind, of what the plant actually spent
    (its kind's spend accounts) with what operation logs absorbed into WIP. Approval posts the gap:

        under-absorbed (spent more):  Dr overhead variance / Cr absorbed <kind>
        over-absorbed  (spent less):  Dr absorbed <kind>   / Cr overhead variance

    so each plant cost center nets to nil for the period and the gap sits in one variance account.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey('snapshot.CompanyModelSnapShot', on_delete=models.PROTECT,
                                related_name='overhead_true_ups')
    run_no = models.CharField(max_length=50, blank=True)
    fiscal_period = models.ForeignKey('accounting.FiscalPeriod', on_delete=models.PROTECT, related_name='+')
    date_from = models.DateField()
    date_to = models.DateField()
    status = models.CharField(max_length=20, choices=TrueUpStatus.choices, default=TrueUpStatus.DRAFT)
    total_actual = _amount()
    total_absorbed = _amount()
    total_variance = _amount()
    pending_amount = _amount()
    computed_at = models.DateTimeField(null=True, blank=True)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    posted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'Overhead True-up'
        ordering = ['-date_to', '-created_at']
        constraints = [
            models.UniqueConstraint(fields=['company', 'run_no'], name='uq_overhead_true_up_no'),
            models.UniqueConstraint(fields=['company', 'fiscal_period'], condition=models.Q(status__in=TRUE_UP_LIVE),
                                    name='uq_overhead_true_up_live_period'),
        ]

    def __str__(self):
        return self.run_no

    def save(self, *args, **kwargs):
        if not self.run_no:
            from system_manager.utils.document_number import next_document_no
            self.run_no = next_document_no(self.company, 'OTU', self.date_to)
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in TRUE_UP_EDITABLE


class OverheadTrueUpLine(models.Model):
    """``variance`` = actual − absorbed: positive is under-absorbed (adverse)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(OverheadTrueUpRun, on_delete=models.CASCADE, related_name='lines')
    cost_center = models.ForeignKey('cost_center.CostCenter', on_delete=models.PROTECT, related_name='+')
    kind = models.CharField(max_length=10, choices=AbsorptionKind.choices)
    actual_amount = _amount()
    absorbed_amount = _amount()
    variance = _amount()
    pending_amount = _amount()
    spend_detail = models.JSONField(default=list, blank=True, encoder=DjangoJSONEncoder,
                                    help_text='[{account, code, name, amount}] behind actual_amount.')

    class Meta:
        verbose_name = 'Overhead True-up Line'
        ordering = ['cost_center__cost_center_name', 'kind']
        constraints = [models.UniqueConstraint(fields=['run', 'cost_center', 'kind'], name='uq_true_up_line')]
