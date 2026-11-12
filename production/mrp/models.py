"""
M-11 MRP-lite: a saved planning run.

A run nets open demand (sales order lines, components of open production orders, optionally the
reorder level) against stock available to promise plus what is already on its way (open production
orders, open requisitions), level by level down the BOMs. Each item short becomes a line suggesting
PRODUCE (producible, with a BOM in force) or PURCHASE; a make-to-order sales line gets its own PRODUCE
line. Acting on a line links the production order or requisition it created, so a line is acted on once.
"""
import uuid
from decimal import Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no
from system_manager.utils.model_utils import ModelSettings

ZERO = Decimal('0')


def _quantity():
    return models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
                               default=ZERO)


class MrpRunStatus(models.TextChoices):
    COMPLETED = 'COMPLETED', 'Completed'
    ARCHIVED = 'ARCHIVED', 'Archived'


class MrpAction(models.TextChoices):
    PRODUCE = 'PRODUCE', 'Produce'
    PURCHASE = 'PURCHASE', 'Purchase'
    NONE = 'NONE', 'Covered'


class MrpRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='mrp_runs')
    run_no = models.CharField(max_length=50, blank=True)
    as_of = models.DateField()
    horizon_date = models.DateField(null=True, blank=True,
                                    help_text='Demand dated after this is left out (undated demand always counts).')
    warehouse = models.ForeignKey('warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='+', help_text='Plan one warehouse only (default: the whole company).')
    include_reorder_level = models.BooleanField(default=False, help_text="Top stock up to each item's minimum level.")
    status = models.CharField(max_length=10, choices=MrpRunStatus.choices, default=MrpRunStatus.COMPLETED)
    line_count = models.PositiveIntegerField(default=0)
    produce_count = models.PositiveIntegerField(default=0)
    purchase_count = models.PositiveIntegerField(default=0)
    notes = models.JSONField(default=list, blank=True)
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'MRP Run'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'run_no'], name='uq_mrp_run_no')]

    def __str__(self):
        return self.run_no

    def save(self, *args, **kwargs):
        if not self.run_no:
            self.run_no = next_document_no(self.company, 'MRP', self.as_of)
        super().save(*args, **kwargs)


class MrpLine(models.Model):
    """Quantities are in the item's base unit. ``net_shortage`` = gross − available − scheduled (≥ 0)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(MrpRun, on_delete=models.CASCADE, related_name='lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    low_level_code = models.PositiveSmallIntegerField(default=0)
    is_producible = models.BooleanField(default=False)
    bom = models.ForeignKey('bom.BillOfMaterial', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    gross_demand = _quantity()
    available = _quantity()
    scheduled_receipts = _quantity()
    net_shortage = _quantity()
    suggested_quantity = _quantity()
    action = models.CharField(max_length=10, choices=MrpAction.choices, default=MrpAction.NONE)
    need_by = models.DateField(null=True, blank=True)
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    order_by = models.DateField(null=True, blank=True, help_text='need_by less the preferred supplier lead time.')
    demand_detail = models.JSONField(default=list, blank=True, encoder=DjangoJSONEncoder,
                                     help_text='[{source, document, quantity, date}] behind gross_demand.')
    supply_detail = models.JSONField(default=list, blank=True, encoder=DjangoJSONEncoder,
                                     help_text='[{source, document, quantity}] behind scheduled_receipts.')
    sales_order_line = models.ForeignKey(
        'sales_order.SalesOrderLine', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Set on a make-to-order line: the order is made for this sales line.')
    production_order = models.ForeignKey(
        'production_order.ProductionOrder', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    requisition = models.ForeignKey(
        'requisition_management.Requisition', null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name = 'MRP Line'
        ordering = ['low_level_code', 'item__name']

    @property
    def is_actioned(self):
        return bool(self.production_order_id or self.requisition_id)
