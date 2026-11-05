"""
Sales invoice (O-05): the tax invoice (Mushak-6.3) that puts the customer's debt on the ledger.

Sources
  DELIVERY       one delivery, at the order's prices
  CONSOLIDATED   several deliveries of one customer (same ship-to and currency) in one invoice
  ORDER          chosen order lines without a delivery: services, or goods when the invoice policy
                 is ON_ORDER
  MILESTONE      a percentage of every line of an order
  DIRECT         a walk-in / counter sale with no order; goods lines are delivered automatically
                 from ``warehouse`` when the invoice is approved

    DRAFT ─submit─▶ PENDING_APPROVAL ─approve─▶ POSTED ─reverse─▶ REVERSED
      │                    └─reject─▶ REJECTED (edit, resubmit)
    cancel / delete

Approval posts Dr AR (customer) / Cr revenue / Cr output VAT and moves ``invoiced_quantity`` on the
order and delivery lines. Collections then settle it (``settled_amount``, ``payment_status``).
A line with a service period credits Deferred revenue instead; ``sales.revenue`` releases it monthly.
"""
from decimal import Decimal

from django.db import models

from sales.common.models import SalesDocument, SalesDocumentLine
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


class InvoiceSource(models.TextChoices):
    DELIVERY = 'DELIVERY', 'From a delivery'
    CONSOLIDATED = 'CONSOLIDATED', 'Consolidated deliveries'
    ORDER = 'ORDER', 'From order lines'
    MILESTONE = 'MILESTONE', 'Milestone (% of order)'
    DIRECT = 'DIRECT', 'Direct / walk-in'


class InvoiceStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    POSTED = 'POSTED', 'Posted'
    REVERSED = 'REVERSED', 'Reversed'
    CANCELLED = 'CANCELLED', 'Cancelled'


class PaymentStatus(models.TextChoices):
    UNPAID = 'UNPAID', 'Unpaid'
    PARTIAL = 'PARTIALLY_PAID', 'Partially paid'
    PAID = 'PAID', 'Paid'


EDITABLE = (InvoiceStatus.DRAFT, InvoiceStatus.REJECTED)
# Invoices whose quantities are spoken for but not yet on the order/delivery lines.
PENDING = (InvoiceStatus.DRAFT, InvoiceStatus.PENDING_APPROVAL, InvoiceStatus.REJECTED)


class SalesInvoice(SalesDocument):
    invoice_no = models.CharField(max_length=60, blank=True)
    source = models.CharField(max_length=15, choices=InvoiceSource.choices, default=InvoiceSource.DIRECT)
    status = models.CharField(max_length=20, choices=InvoiceStatus.choices, default=InvoiceStatus.DRAFT)
    sales_order = models.ForeignKey(
        'sales_order.SalesOrder', null=True, blank=True, on_delete=models.PROTECT, related_name='invoices',
        help_text='Set when every line comes from one order.')
    deliveries = models.ManyToManyField('delivery.Delivery', blank=True, related_name='invoices')
    milestone_percent = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Direct invoices: where goods lines are delivered from.')
    due_date = models.DateField(null=True, blank=True)
    vat_challan_no = models.CharField(max_length=60, blank=True, default='', help_text='Mushak-6.3 serial.')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    settled_amount = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO,
                                         help_text='Receipts, advances and certificates set against it.')
    payment_status = models.CharField(max_length=15, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    reverse_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Sales Invoice'
        verbose_name_plural = 'Sales Invoices'
        ordering = ['-document_date', '-invoice_no']
        constraints = [models.UniqueConstraint(fields=['company', 'invoice_no'], name='uq_sales_invoice_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status']),
                   models.Index(fields=['customer', 'payment_status'])]

    def __str__(self):
        return self.invoice_no

    def save(self, *args, **kwargs):
        if not self.invoice_no:
            self.invoice_no = next_document_no(self.company, 'SI', self.document_date)
        super().save(*args, **kwargs)

    PRICE_LIST_KIND = 'SALES'

    @property
    def is_editable(self):
        return self.status in EDITABLE

    @property
    def open_amount(self):
        if self.status != InvoiceStatus.POSTED:
            return ZERO
        return max(ZERO, self.grand_total - self.settled_amount)

    @property
    def is_overdue(self):
        from django.utils import timezone
        return bool(self.open_amount and self.due_date and self.due_date < timezone.localdate())


class SalesInvoiceLine(SalesDocumentLine):
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.CASCADE, related_name='lines')
    sales_order_line = models.ForeignKey(
        'sales_order.SalesOrderLine', null=True, blank=True, on_delete=models.PROTECT, related_name='invoice_lines')
    delivery_line = models.ForeignKey(
        'delivery.DeliveryLine', null=True, blank=True, on_delete=models.PROTECT, related_name='invoice_lines')
    service_start = models.DateField(null=True, blank=True,
                                     help_text='With service_end: billed ahead, earned month by month (deferred).')
    service_end = models.DateField(null=True, blank=True)

    class Meta(SalesDocumentLine.Meta):
        pass

    @property
    def is_deferred(self):
        return bool(self.service_start and self.service_end)
