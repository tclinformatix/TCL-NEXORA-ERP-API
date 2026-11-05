"""
Sales returns and credit / debit notes (O-07, O-08).

SalesReturn (RMA)   goods coming back against a delivery. Receiving them puts the stock back at the
                    cost it left at (SALES_RETURN; damaged goods into QUARANTINE) and reverses the cost
                    of sales: Dr Inventory / Cr COGS. No signatory step — like a delivery, receiving is
                    the control; the money side is the credit note.

    DRAFT ─receive─▶ RECEIVED ─reverse─▶ REVERSED
      └─cancel─▶ CANCELLED

CreditNote          what the customer no longer owes: a return, a price adjustment or a rebate.
                    Approval posts Dr Sales returns / Dr Output VAT / Cr AR (customer) and sets the note
                    against its invoice; anything left over is a credit the customer can use later.
DebitNote           an extra charge on top of an invoice. Approval posts Dr AR / Cr Revenue / Cr Output
                    VAT and the note becomes an open item for Collections.

    DRAFT ─submit─▶ PENDING_APPROVAL ─approve─▶ POSTED ─reverse─▶ REVERSED
      │                    └─reject─▶ REJECTED (edit, resubmit)
    cancel / delete
"""
import uuid
from decimal import Decimal

from django.db import models

from sales.common.models import SalesDocument, SalesDocumentLine
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


def _money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, **kwargs)


# ── sales return ────────────────────────────────────────────────────────────────────────────────

class ReturnStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    RECEIVED = 'RECEIVED', 'Received'
    REVERSED = 'REVERSED', 'Reversed'
    CANCELLED = 'CANCELLED', 'Cancelled'


class ReturnCondition(models.TextChoices):
    GOOD = 'GOOD', 'Good — back to available stock'
    DAMAGED = 'DAMAGED', 'Damaged — to quarantine for QC'


class SalesReturn(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='sales_returns')
    return_no = models.CharField(max_length=60, blank=True)
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT,
                                 related_name='sales_returns')
    delivery = models.ForeignKey('delivery.Delivery', on_delete=models.PROTECT, related_name='returns')
    invoice = models.ForeignKey(
        'sales_invoice.SalesInvoice', null=True, blank=True, on_delete=models.PROTECT, related_name='returns',
        help_text='Set when the returned goods were invoiced: the return then raises a credit note.')
    warehouse = models.ForeignKey('warehouse_management.Warehouse', on_delete=models.PROTECT, related_name='+')
    return_date = models.DateField()
    reason = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=12, choices=ReturnStatus.choices, default=ReturnStatus.DRAFT)
    total_cost = _money(help_text='Cost of the goods taken back (base currency).')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    received_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    received_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default='')
    reverse_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Sales Return'
        verbose_name_plural = 'Sales Returns'
        ordering = ['-return_date', '-return_no']
        constraints = [models.UniqueConstraint(fields=['company', 'return_no'], name='uq_sales_return_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.return_no

    def save(self, *args, **kwargs):
        if not self.return_no:
            self.return_no = next_document_no(self.company, 'SR', self.return_date)
        super().save(*args, **kwargs)


class SalesReturnLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sales_return = models.ForeignKey(SalesReturn, on_delete=models.CASCADE, related_name='lines')
    line_no = models.PositiveIntegerField(default=1)
    delivery_line = models.ForeignKey('delivery.DeliveryLine', on_delete=models.PROTECT, related_name='return_lines')
    invoice_line = models.ForeignKey(
        'sales_invoice.SalesInvoiceLine', null=True, blank=True, on_delete=models.PROTECT,
        related_name='return_lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', on_delete=models.PROTECT, related_name='+')
    quantity = models.DecimalField(max_digits=18, decimal_places=3, help_text='In the order unit.')
    base_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    condition = models.CharField(max_length=10, choices=ReturnCondition.choices, default=ReturnCondition.GOOD)
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    batch = models.ForeignKey('inventory_management.Batch', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='+')
    serial_numbers = models.JSONField(default=list, blank=True)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO,
                                    help_text='Per base unit: the cost the goods left at.')
    total_cost = _money()

    class Meta:
        ordering = ['line_no']


# ── credit / debit notes ────────────────────────────────────────────────────────────────────────

class NoteStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    REJECTED = 'REJECTED', 'Rejected'
    POSTED = 'POSTED', 'Posted'
    REVERSED = 'REVERSED', 'Reversed'
    CANCELLED = 'CANCELLED', 'Cancelled'


NOTE_EDITABLE = (NoteStatus.DRAFT, NoteStatus.REJECTED)
NOTE_DEAD = (NoteStatus.CANCELLED, NoteStatus.REVERSED)


class CreditNoteReason(models.TextChoices):
    RETURN = 'RETURN', 'Goods returned'
    PRICE_ADJUSTMENT = 'PRICE_ADJUSTMENT', 'Price adjustment'
    REBATE = 'REBATE', 'Rebate / allowance'
    OTHER = 'OTHER', 'Other'


class DebitNoteReason(models.TextChoices):
    PRICE_ADJUSTMENT = 'PRICE_ADJUSTMENT', 'Price adjustment'
    ADDITIONAL_CHARGE = 'ADDITIONAL_CHARGE', 'Additional charge'
    OTHER = 'OTHER', 'Other'


class CreditNote(SalesDocument):
    note_no = models.CharField(max_length=60, blank=True)
    reason = models.CharField(max_length=20, choices=CreditNoteReason.choices, default=CreditNoteReason.PRICE_ADJUSTMENT)
    status = models.CharField(max_length=20, choices=NoteStatus.choices, default=NoteStatus.DRAFT)
    invoice = models.ForeignKey(
        'sales_invoice.SalesInvoice', null=True, blank=True, on_delete=models.PROTECT, related_name='credit_notes',
        help_text='The invoice it reduces. Blank = a free-standing credit for the customer.')
    sales_return = models.OneToOneField(
        SalesReturn, null=True, blank=True, on_delete=models.PROTECT, related_name='credit_note')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    applied_amount = _money(help_text='Set against invoices / debit notes.')
    reverse_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Credit Note'
        verbose_name_plural = 'Credit Notes'
        ordering = ['-document_date', '-note_no']
        constraints = [models.UniqueConstraint(fields=['company', 'note_no'], name='uq_credit_note_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.note_no

    def save(self, *args, **kwargs):
        if not self.note_no:
            self.note_no = next_document_no(self.company, 'CN', self.document_date)
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in NOTE_EDITABLE

    @property
    def unapplied_amount(self):
        if self.status != NoteStatus.POSTED:
            return ZERO
        return max(ZERO, self.grand_total - self.applied_amount)


class CreditNoteLine(SalesDocumentLine):
    note = models.ForeignKey(CreditNote, on_delete=models.CASCADE, related_name='lines')
    invoice_line = models.ForeignKey(
        'sales_invoice.SalesInvoiceLine', null=True, blank=True, on_delete=models.PROTECT,
        related_name='credit_lines')
    return_line = models.ForeignKey(
        SalesReturnLine, null=True, blank=True, on_delete=models.PROTECT, related_name='credit_lines')

    class Meta(SalesDocumentLine.Meta):
        pass


class DebitNote(SalesDocument):
    note_no = models.CharField(max_length=60, blank=True)
    reason = models.CharField(max_length=20, choices=DebitNoteReason.choices, default=DebitNoteReason.PRICE_ADJUSTMENT)
    status = models.CharField(max_length=20, choices=NoteStatus.choices, default=NoteStatus.DRAFT)
    invoice = models.ForeignKey(
        'sales_invoice.SalesInvoice', null=True, blank=True, on_delete=models.PROTECT, related_name='debit_notes')
    due_date = models.DateField(null=True, blank=True)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    settled_amount = _money(help_text='Receipts, credit notes and write-offs set against it.')
    reverse_reason = models.TextField(blank=True, default='')
    cancel_reason = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = 'Debit Note'
        verbose_name_plural = 'Debit Notes'
        ordering = ['-document_date', '-note_no']
        constraints = [models.UniqueConstraint(fields=['company', 'note_no'], name='uq_debit_note_no')]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['customer', 'status'])]

    def __str__(self):
        return self.note_no

    def save(self, *args, **kwargs):
        if not self.note_no:
            self.note_no = next_document_no(self.company, 'DBN', self.document_date)
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status in NOTE_EDITABLE

    @property
    def open_amount(self):
        if self.status != NoteStatus.POSTED:
            return ZERO
        return max(ZERO, self.grand_total - self.settled_amount)


class DebitNoteLine(SalesDocumentLine):
    note = models.ForeignKey(DebitNote, on_delete=models.CASCADE, related_name='lines')

    class Meta(SalesDocumentLine.Meta):
        pass
