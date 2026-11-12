"""
Delivery (challan / truck ticket): goods leaving a warehouse against an open sales order.

    DRAFT ──dispatch──▶ DISPATCHED ──mark delivered──▶ DELIVERED
      │                     │                              │
    cancel               reverse (nothing invoiced yet) ◀──┘

Dispatch moves the stock (SALES_ISSUE) and sends the cost-of-sales voucher to Finance. A supply
to one of our own projects (INTERNAL_PROJECT order) is issued through a MaterialIssue instead, so
project WIP / direct cost and BOQ consumption work exactly as for a store issue; the transfer-price
value is kept on the delivery as a memo and never posted.
"""
import os
import uuid
from decimal import Decimal

from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')
MAX_POD_FILES = 5


def _money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, **kwargs)


class DeliveryStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    DISPATCHED = 'DISPATCHED', 'Dispatched'
    DELIVERED = 'DELIVERED', 'Delivered'
    CANCELLED = 'CANCELLED', 'Cancelled'
    REVERSED = 'REVERSED', 'Reversed'


SHIPPED = (DeliveryStatus.DISPATCHED, DeliveryStatus.DELIVERED)


class Delivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='deliveries')
    delivery_no = models.CharField(max_length=60, blank=True)
    sales_order = models.ForeignKey('sales_order.SalesOrder', on_delete=models.PROTECT, related_name='deliveries')
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT, related_name='deliveries')
    warehouse = models.ForeignKey('warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='+')
    ship_to = models.ForeignKey(
        'customer_management.CustomerAddress', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    delivery_date = models.DateField()
    status = models.CharField(max_length=12, choices=DeliveryStatus.choices, default=DeliveryStatus.DRAFT)

    vehicle_no = models.CharField(max_length=40, blank=True, default='')
    driver_name = models.CharField(max_length=120, blank=True, default='')
    driver_phone = models.CharField(max_length=40, blank=True, default='')
    ticket_no = models.CharField(max_length=60, blank=True, default='', help_text='Weighbridge / truck ticket no.')
    dispatched_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    received_by = models.CharField(max_length=120, blank=True, default='', help_text='Who signed for it on site.')
    pod_notes = models.TextField(blank=True, default='')
    notes = models.TextField(blank=True, default='')

    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    material_issue = models.ForeignKey(
        'material_issue.MaterialIssue', null=True, blank=True, on_delete=models.PROTECT, related_name='deliveries',
        help_text='Own-project supply: the issue that moved the stock and costed the project.')
    cogs_amount = _money(help_text='Cost of the goods at dispatch (base currency).')
    memo_transfer_value = _money(help_text='Own-project supply at the transfer price. Never posted.')
    reverse_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')

    dispatched_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Delivery'
        verbose_name_plural = 'Deliveries'
        ordering = ['-delivery_date', '-delivery_no']
        constraints = [models.UniqueConstraint(fields=['company', 'delivery_no'], name='uq_delivery_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.delivery_no

    def save(self, *args, **kwargs):
        if not self.delivery_no:
            self.delivery_no = next_document_no(self.company, 'DN', self.delivery_date)
        super().save(*args, **kwargs)

    @property
    def is_internal(self):
        return self.sales_order.order_type == 'INTERNAL_PROJECT'

    @property
    def memo_margin(self):
        """Own-project supply only: transfer price less actual cost — the plant's notional margin, never posted."""
        return self.memo_transfer_value - self.cogs_amount if self.is_internal else None


class DeliveryLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name='lines')
    line_no = models.PositiveIntegerField(default=1)
    sales_order_line = models.ForeignKey(
        'sales_order.SalesOrderLine', on_delete=models.PROTECT, related_name='delivery_lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', on_delete=models.PROTECT, related_name='+')
    quantity = models.DecimalField(max_digits=18, decimal_places=3, help_text='In the order unit.')
    base_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    batch = models.ForeignKey('inventory_management.Batch', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='+')
    serial_numbers = models.JSONField(default=list, blank=True)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, help_text='Per base unit.')
    total_cost = _money()
    memo_transfer_value = _money()
    invoiced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    returned_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO,
                                            help_text='Taken back on received sales returns.')

    class Meta:
        ordering = ['line_no']

    @property
    def uninvoiced_quantity(self):
        return max(ZERO, self.quantity - self.invoiced_quantity)

    @property
    def memo_margin(self):
        return self.memo_transfer_value - self.total_cost if self.delivery.is_internal else None


def pod_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    d = instance.delivery
    return f'delivery_pod/{d.company_id}/{d.pk}/{uuid.uuid4().hex}{ext}'


class DeliveryAttachment(models.Model):
    """Signed proof of delivery and other site paperwork. Stored under a generated name."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(upload_to=pod_path, max_length=500)
    original_name = models.CharField(max_length=255)
    file_kind = models.CharField(max_length=20)
    content_type = models.CharField(max_length=100)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    description = models.CharField(max_length=255, blank=True, default='')
    uploaded_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['uploaded_at']
        constraints = [models.UniqueConstraint(fields=['delivery', 'sha256'], name='uq_delivery_attachment_file')]


@receiver(post_delete, sender=DeliveryAttachment)
def _remove_stored_file(sender, instance, **kwargs):
    if instance.file:
        name, storage = instance.file.name, instance.file.storage
        transaction.on_commit(lambda: storage.exists(name) and storage.delete(name))
