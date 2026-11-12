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
