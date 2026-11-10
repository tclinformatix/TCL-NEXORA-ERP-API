"""
Bills of materials: what goes into one batch of a producible item and what comes out of it.

A BOM makes ``output_quantity`` of ``item`` (the main product) from its components, optionally along
a routing, and may also yield co-products (sharing the cost by ``cost_share_percent``) and by-products
(valued at ``recovery_unit_value`` and credited off the cost). A component that is itself producible is
made from its own item's default BOM, so BOMs nest.

BOMs are versioned like price lists: a version is edited while DRAFT or REJECTED, goes through the
signatory chain, and approving version n+1 supersedes version n. Only an APPROVED version is used to
explode, cost or (Phase 6) produce. ``is_default`` marks the family production uses for its item.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_master_code
from system_manager.utils.model_utils import ModelSettings

ZERO = Decimal('0')
HUNDRED = Decimal('100')


def _quantity(**kwargs):
    return models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        validators=[MinValueValidator(ZERO)], **kwargs)


class BOMStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    SUPERSEDED = 'SUPERSEDED', 'Superseded'
    ARCHIVED = 'ARCHIVED', 'Archived'


EDITABLE_STATUSES = (BOMStatus.DRAFT, BOMStatus.REJECTED)


class IssueMethod(models.TextChoices):
    MANUAL = 'MANUAL', 'Manual issue'
    BACKFLUSH = 'BACKFLUSH', 'Backflush on output'


class OutputType(models.TextChoices):
    CO_PRODUCT = 'CO_PRODUCT', 'Co-product'
    BY_PRODUCT = 'BY_PRODUCT', 'By-product'


class BillOfMaterial(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='bills_of_material')
    code = models.CharField(max_length=50, blank=True, help_text='Shared by every version of the BOM.')
    name = models.CharField(max_length=150)
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='boms')
    output_quantity = _quantity(default=Decimal('1'))
    output_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', on_delete=models.PROTECT, related_name='bom_outputs',
        help_text="Defaults to the item's base unit.")
    routing = models.ForeignKey(
        'production_setup.Routing', null=True, blank=True, on_delete=models.PROTECT, related_name='boms')
    is_default = models.BooleanField(default=False, help_text='The BOM production uses for this item.')
    valid_from = models.DateField()

    version = models.PositiveIntegerField(default=1)
    previous_version = models.OneToOneField(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='next_version')
    status = models.CharField(max_length=20, choices=BOMStatus.choices, default=BOMStatus.DRAFT)
    remarks = models.TextField(blank=True, default='')

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='approved_boms')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_boms')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_boms')

    class Meta:
        verbose_name = 'Bill of Material'
        verbose_name_plural = 'Bills of Material'
        ordering = ['code', '-version']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code', 'version'], name='uq_bom_code_version'),
            models.CheckConstraint(condition=models.Q(output_quantity__gt=0), name='ck_bom_output_positive'),
        ]
        indexes = [models.Index(fields=['company', 'item', 'status'])]

    def __str__(self):
        return f'{self.code} v{self.version} — {self.name}'

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_master_code(self.company, 'BOM')
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in EDITABLE_STATUSES

    @property
    def main_cost_share(self):
        """What is left of the cost for the main product once co-products take their share."""
        return HUNDRED - sum((o.cost_share_percent for o in self.outputs.all()
                              if o.output_type == OutputType.CO_PRODUCT), ZERO)


class BOMComponent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.CASCADE, related_name='components')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='bom_components')
    quantity = _quantity(help_text='Per output_quantity of the BOM, before scrap.')
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', on_delete=models.PROTECT,
                            related_name='bom_components')
    scrap_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=ZERO,
        validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('99'))],
        help_text='Expected loss; the gross requirement is quantity × (1 + scrap %).')
    issue_method = models.CharField(max_length=10, choices=IssueMethod.choices, default=IssueMethod.MANUAL)
    operation_sequence = models.PositiveIntegerField(
        null=True, blank=True, help_text='Routing operation the component is consumed at (backflush point).')
    notes = models.CharField(max_length=255, blank=True, default='')
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['bom', 'position']

    def __str__(self):
        return f'{self.item} × {self.quantity}'


class BOMOutput(models.Model):
    """A co-product or by-product the BOM yields besides its main item."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.CASCADE, related_name='outputs')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='bom_outputs')
    output_type = models.CharField(max_length=12, choices=OutputType.choices, default=OutputType.BY_PRODUCT)
    quantity = _quantity(help_text='Per output_quantity of the BOM.')
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', on_delete=models.PROTECT,
                            related_name='bom_output_lines')
    cost_share_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=ZERO,
        validators=[MinValueValidator(ZERO), MaxValueValidator(HUNDRED)],
        help_text='Co-products: share of the batch cost they carry.')
    recovery_unit_value = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=ZERO,
        validators=[MinValueValidator(ZERO)],
        help_text='By-products: value per unit credited off the batch cost.')
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['bom', 'position']

    def __str__(self):
        return f'{self.get_output_type_display()} {self.item}'
