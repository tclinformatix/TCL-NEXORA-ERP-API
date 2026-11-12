"""
Production orders: make ``quantity`` of a producible item from an approved BOM along its routing.

The BOM is snapshotted onto the order as one level of components, the routing as operations and the
BOM's co-/by-products as outputs (alongside the main product), so later BOM versions never change an
order in flight. A producible component is issued from stock like any other; its own production order
comes from MRP.

Lifecycle: DRAFT → PENDING_APPROVAL → APPROVED → RELEASED → IN_PROGRESS → COMPLETED → CLOSED, or
REJECTED / CANCELLED. Release freezes the standard cost (the BOM roll-up on the release date) and holds
the components in stock. Production receipts value outputs at that standard; whatever actual cost
differs stays in WIP until close moves it to the variance account (``production.costing``).

Quantities on the order and its snapshots are in each item's base unit.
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


class OrderStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    APPROVED = 'APPROVED', 'Approved'
    RELEASED = 'RELEASED', 'Released'
    IN_PROGRESS = 'IN_PROGRESS', 'In progress'
    COMPLETED = 'COMPLETED', 'Completed'
    CLOSED = 'CLOSED', 'Closed'
    CANCELLED = 'CANCELLED', 'Cancelled'


EDITABLE_STATUSES = (OrderStatus.DRAFT, OrderStatus.REJECTED)
ACTIVE_STATUSES = (OrderStatus.RELEASED, OrderStatus.IN_PROGRESS)


class OrderSource(models.TextChoices):
    MANUAL = 'MANUAL', 'Manual'
    SALES_ORDER = 'SALES_ORDER', 'Sales order (make to order)'
    PROJECT = 'PROJECT', 'Project demand'
    REPLENISHMENT = 'REPLENISHMENT', 'Replenishment'


class OutputRole(models.TextChoices):
    MAIN = 'MAIN', 'Main product'
    CO_PRODUCT = 'CO_PRODUCT', 'Co-product'
    BY_PRODUCT = 'BY_PRODUCT', 'By-product'
    SCRAP = 'SCRAP', 'Recoverable scrap'


class ProductionOrder(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='production_orders')
    order_no = models.CharField(max_length=50, blank=True)
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='production_orders')
    bom = models.ForeignKey('bom.BillOfMaterial', on_delete=models.PROTECT, related_name='production_orders')
    routing = models.ForeignKey(
        'production_setup.Routing', null=True, blank=True, on_delete=models.PROTECT, related_name='production_orders')
    quantity = _quantity(help_text="To make, in the item's base unit.")
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='production_orders',
        help_text='Plant store: components come from it and outputs go into it by default.')
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', on_delete=models.PROTECT, related_name='production_orders',
        help_text='WIP vouchers are booked here.')
    source = models.CharField(max_length=15, choices=OrderSource.choices, default=OrderSource.MANUAL)
    sales_order_line = models.ForeignKey(
        'sales_order.SalesOrderLine', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_orders')
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    planned_start = models.DateField()
    planned_end = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=OrderStatus.choices, default=OrderStatus.DRAFT)
    remarks = models.TextField(blank=True, default='')

    # Standard cost frozen at release (the BOM roll-up for this quantity on the release date).
    released_at = models.DateTimeField(null=True, blank=True)
    standard_date = models.DateField(null=True, blank=True)
    std_material = _amount()
    std_labour = _amount()
    std_machine = _amount()
    std_overhead = _amount()
    std_recovery = _amount(help_text='By-product recovery value.')
    std_batch_cost = _amount()
    main_cost_share = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal('100'))
    std_unit_cost = _amount(help_text='Per base unit of the main product.')

    received_quantity = _quantity(help_text='Main product received so far.')
    completed_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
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
        verbose_name = 'Production Order'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['company', 'order_no'], name='uq_production_order_no'),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='ck_production_order_quantity'),
        ]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['company', 'item'])]

    def __str__(self):
        return f'{self.order_no} — {self.item}'

    def save(self, *args, **kwargs):
        if not self.order_no:
            self.order_no = next_document_no(self.company, 'PRO')
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in EDITABLE_STATUSES

    @property
    def std_conversion(self):
        return self.std_labour + self.std_machine + self.std_overhead

    @property
    def cost_sheet(self):
        """The sheet the order is closed on (None while open or after a reopen)."""
        return self.cost_sheets.filter(reopened_at__isnull=True).order_by('-closed_at').first()

    @property
    def main_output(self):
        return self.outputs.filter(role=OutputRole.MAIN).first()


class ProductionOrderComponent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='components')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    required_quantity = _quantity(help_text='Gross (scrap included), base unit.')
    issue_method = models.CharField(max_length=10, default='MANUAL')
    operation_sequence = models.PositiveIntegerField(null=True, blank=True)
    std_unit_cost = _amount(help_text='Per base unit, frozen at release.')
    reserved_quantity = _quantity()
    issued_quantity = _quantity(help_text='Net of returns.')
    issued_value = _amount(help_text='Net value issued to WIP.')
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'position']

    def __str__(self):
        return f'{self.item} × {self.required_quantity}'

    @property
    def outstanding_quantity(self):
        return max(ZERO, self.required_quantity - self.issued_quantity)


class ProductionOrderOperation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='operations')
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=150)
    work_center = models.ForeignKey('production_setup.WorkCenter', on_delete=models.PROTECT, related_name='+')
    setup_hours = _quantity()
    run_hours_per_unit = models.DecimalField(max_digits=18, decimal_places=6, default=ZERO)
    planned_hours = _quantity()
    is_milestone = models.BooleanField(default=False)
    std_labour = _amount()
    std_machine = _amount()
    std_overhead = _amount()
    actual_labour_hours = _quantity()
    actual_machine_hours = _quantity()
    output_quantity = _quantity()
    absorbed_labour = _amount()
    absorbed_machine = _amount()
    absorbed_overhead = _amount()

    class Meta:
        ordering = ['order', 'sequence']
        constraints = [models.UniqueConstraint(fields=['order', 'sequence'], name='uq_order_operation_sequence')]

    def __str__(self):
        return f'{self.sequence} {self.name}'

    @property
    def std_total(self):
        return self.std_labour + self.std_machine + self.std_overhead

    @property
    def absorbed_total(self):
        return self.absorbed_labour + self.absorbed_machine + self.absorbed_overhead


class ProductionOrderOutput(models.Model):
    """What the order yields: the main product, the BOM's co-/by-products, and scrap received ad hoc."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='outputs')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    role = models.CharField(max_length=12, choices=OutputRole.choices)
    planned_quantity = _quantity()
    cost_share_percent = models.DecimalField(max_digits=7, decimal_places=3, default=ZERO)
    std_unit_value = _amount(help_text='Per base unit: standard cost (main/co) or recovery value (by/scrap).')
    received_quantity = _quantity()
    received_value = _amount()
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'position']
        constraints = [models.UniqueConstraint(fields=['order', 'item'], name='uq_order_output_item')]

    def __str__(self):
        return f'{self.get_role_display()}: {self.item}'
