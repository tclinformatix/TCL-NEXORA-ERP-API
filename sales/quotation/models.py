"""
Quotation: a priced offer to a customer, valid until a date. Revisions keep the number and bump
``revision``; the old revision is marked REVISED. An approved quotation converts into one or more
sales orders (``sales.sales_order.utils.sales_order_service.create_from_quotation``), each line
tracking how much of it has been ordered.
"""
from decimal import Decimal

from django.db import models
from django.utils import timezone

from sales.common.models import SalesDocument, SalesDocumentLine
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


class QuotationStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    PARTIALLY_CONVERTED = 'PARTIALLY_CONVERTED', 'Partially ordered'
    CONVERTED = 'CONVERTED', 'Ordered'
    LOST = 'LOST', 'Lost'
    REVISED = 'REVISED', 'Revised'
    CANCELLED = 'CANCELLED', 'Cancelled'


EDITABLE = (QuotationStatus.DRAFT, QuotationStatus.REJECTED)
CONVERTIBLE = (QuotationStatus.APPROVED, QuotationStatus.PARTIALLY_CONVERTED)


class LostReason(models.TextChoices):
    PRICE = 'PRICE', 'Price too high'
    COMPETITOR = 'COMPETITOR', 'Went to a competitor'
    DELIVERY = 'DELIVERY', 'Delivery time'
    SPECIFICATION = 'SPECIFICATION', 'Specification / quality'
    NO_DECISION = 'NO_DECISION', 'No decision / project dropped'
    EXPIRED = 'EXPIRED', 'Expired without reply'
    OTHER = 'OTHER', 'Other'


class Quotation(SalesDocument):
    quotation_no = models.CharField(max_length=60, blank=True)
    revision = models.PositiveIntegerField(default=0)
    revision_of = models.OneToOneField(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='next_revision')
    valid_until = models.DateField()
    status = models.CharField(max_length=20, choices=QuotationStatus.choices, default=QuotationStatus.DRAFT)
    lost_reason = models.CharField(max_length=20, choices=LostReason.choices, blank=True, default='')
    lost_remarks = models.TextField(blank=True, default='')
    lost_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Quotation'
        verbose_name_plural = 'Quotations'
        ordering = ['-document_date', '-quotation_no', '-revision']
        constraints = [
            models.UniqueConstraint(fields=['company', 'quotation_no', 'revision'], name='uq_quotation_no_revision'),
        ]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.display_no

    def save(self, *args, **kwargs):
        if not self.quotation_no:
            self.quotation_no = next_document_no(self.company, 'QTN', self.document_date)
        super().save(*args, **kwargs)

    @property
    def display_no(self):
        return f'{self.quotation_no}-R{self.revision}' if self.revision else self.quotation_no

    @property
    def is_expired(self):
        return self.valid_until < timezone.localdate()

    @property
    def is_editable(self):
        return self.status in EDITABLE


class QuotationLine(SalesDocumentLine):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name='lines')
    ordered_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, help_text='Quantity already on sales orders.')

    class Meta(SalesDocumentLine.Meta):
        pass

    @property
    def remaining_quantity(self):
        return max(ZERO, self.quantity - self.ordered_quantity)
