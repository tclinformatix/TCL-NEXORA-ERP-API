"""
Sales order: the customer's confirmed order. It is credit-checked at submit, approved through the
signatory chain, then reserves stock for its stock lines. Deliveries and invoices (Phase 3) move
``delivered_quantity`` / ``invoiced_quantity`` on its lines.

Types
  STANDARD          goods and services to a customer
  SERVICE           service / non-stock lines only, nothing to deliver from a store
  INTERNAL_PROJECT  supply to one of our own projects: priced from the TRANSFER list as a memo
                    value, never invoiced, no credit check; delivered at cost through MaterialIssue
  INTERCOMPANY      to a sister company (an INTERCOMPANY customer), priced from the IC list
  BLANKET           a framework quantity at agreed prices, drawn down by call-off orders; it
                    reserves nothing and is not credit exposure — its call-offs are
"""
import uuid
from decimal import Decimal

from django.db import models

from sales.common.models import SalesDocument, SalesDocumentLine
from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


class SalesOrderType(models.TextChoices):
    STANDARD = 'STANDARD', 'Standard'
    SERVICE = 'SERVICE', 'Service'
    INTERNAL_PROJECT = 'INTERNAL_PROJECT', 'Supply to own project'
    INTERCOMPANY = 'INTERCOMPANY', 'Inter-company'
    BLANKET = 'BLANKET', 'Blanket / framework'


class SalesOrderStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    CREDIT_HOLD = 'CREDIT_HOLD', 'Credit hold'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    APPROVED = 'APPROVED', 'Open'
    PARTIALLY_DELIVERED = 'PARTIALLY_DELIVERED', 'Partially delivered'
    DELIVERED = 'DELIVERED', 'Delivered'
    ON_HOLD = 'ON_HOLD', 'On hold'
    CLOSED = 'CLOSED', 'Closed'
    CANCELLED = 'CANCELLED', 'Cancelled'


class CreditStatus(models.TextChoices):
    NOT_CHECKED = 'NOT_CHECKED', 'Not checked'
    NOT_REQUIRED = 'NOT_REQUIRED', 'Not required'
    PASSED = 'PASSED', 'Within limit'
    WARNED = 'WARNED', 'Over limit (warned)'
    BLOCKED = 'BLOCKED', 'Blocked'
    RELEASED = 'RELEASED', 'Released by override'


class Fulfilment(models.TextChoices):
    STOCK = 'STOCK', 'From stock'
    MAKE_TO_ORDER = 'MAKE_TO_ORDER', 'Make to order'


EDITABLE = (SalesOrderStatus.DRAFT, SalesOrderStatus.REJECTED, SalesOrderStatus.CREDIT_HOLD)
AMENDABLE = (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED, SalesOrderStatus.ON_HOLD)
OPEN = (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED, SalesOrderStatus.ON_HOLD)


class SalesOrder(SalesDocument):
    order_no = models.CharField(max_length=60, blank=True)
    order_type = models.CharField(max_length=20, choices=SalesOrderType.choices, default=SalesOrderType.STANDARD)
    status = models.CharField(max_length=20, choices=SalesOrderStatus.choices, default=SalesOrderStatus.DRAFT)
    quotation = models.ForeignKey(
        'quotation.Quotation', null=True, blank=True, on_delete=models.PROTECT, related_name='sales_orders')
    blanket_order = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='call_offs',
        help_text='The blanket order this call-off draws from.')
    requested_date = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True, help_text='Blanket orders: last date for call-offs.')
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Default ship-from warehouse for the lines.')
    advance_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=ZERO, help_text='Advance asked for on the proforma.')

    credit_status = models.CharField(max_length=15, choices=CreditStatus.choices, default=CreditStatus.NOT_CHECKED)
    credit_message = models.TextField(blank=True, default='')
    credit_released_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    credit_released_at = models.DateTimeField(null=True, blank=True)
    credit_release_reason = models.TextField(blank=True, default='')
    credit_released_amount = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)

    amendment_no = models.PositiveIntegerField(default=0)
    hold_reason = models.TextField(blank=True, default='')
    close_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')
    invoiced_amount = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)

    class Meta:
        verbose_name = 'Sales Order'
        verbose_name_plural = 'Sales Orders'
        ordering = ['-document_date', '-order_no']
        constraints = [models.UniqueConstraint(fields=['company', 'order_no'], name='uq_sales_order_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.order_no

    def save(self, *args, **kwargs):
        if not self.order_no:
            self.order_no = next_document_no(self.company, 'SO', self.document_date)
        super().save(*args, **kwargs)

    @property
    def PRICE_LIST_KIND(self):
        from sales.pricing.models import PriceListKind
        return {SalesOrderType.INTERNAL_PROJECT: PriceListKind.TRANSFER,
                SalesOrderType.INTERCOMPANY: PriceListKind.INTERCOMPANY}.get(self.order_type, PriceListKind.SALES)

    @property
    def is_editable(self):
        return self.status in EDITABLE

    @property
    def needs_credit_check(self):
        return self.order_type not in (SalesOrderType.INTERNAL_PROJECT, SalesOrderType.BLANKET)


class SalesOrderLine(SalesDocumentLine):
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='lines')
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    fulfilment = models.CharField(max_length=15, choices=Fulfilment.choices, default=Fulfilment.STOCK)
    requested_date = models.DateField(null=True, blank=True)
    quotation_line = models.ForeignKey(
        'quotation.QuotationLine', null=True, blank=True, on_delete=models.PROTECT, related_name='sales_order_lines')
    blanket_line = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='call_off_lines')
    reserved_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, help_text='Base units held for this line.')
    delivered_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    invoiced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    closed_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, help_text='Short-closed: will not be delivered.')

    class Meta(SalesDocumentLine.Meta):
        pass

    @property
    def open_quantity(self):
        """Still to deliver (order units)."""
        return max(ZERO, self.quantity - self.delivered_quantity - self.closed_quantity)

    @property
    def uninvoiced_quantity(self):
        return max(ZERO, self.quantity - self.closed_quantity - max(self.delivered_quantity, self.invoiced_quantity))


class SalesOrderAdvance(models.Model):
    """An ADVANCE receipt (or part of one) set aside for this order; invoices adjust it later."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='advances')
    receipt = models.ForeignKey(
        'receipt_management.Receipt', on_delete=models.PROTECT, related_name='sales_order_advances')
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    adjusted_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, help_text='Already set off against invoices.')
    linked_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='+')
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['linked_at']
        constraints = [models.UniqueConstraint(fields=['sales_order', 'receipt'], name='uq_sales_order_advance')]
