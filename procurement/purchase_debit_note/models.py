"""
Procurement Debit Note (Supplier Purchase Return) models
========================================================
A Debit Note is raised when QC rejects received goods that are returned to the
supplier. It reduces the amount payable. Models live in the procurement app
(re-exported from procurement/models.py), mirroring PurchasePayableRecord.

On Debit Note approval the posting cascade:
  1. withdraws the rejected quantity from QUARANTINE stock
  2. posts Dr Accounts Payable / Cr Inventory (per item category)
  3. reduces the linked PurchasePayableRecord
"""

import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

_ZERO = Decimal('0')


class DebitNoteStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    POSTED = 'POSTED', 'Posted'
    REJECTED = 'REJECTED', 'Rejected'


class DebitNoteReasonType(models.TextChoices):
    RETURN = 'RETURN', 'Return to Vendor'
    SCRAP = 'SCRAP', 'Scrap / Write-off'
    PRICE_ADJUSTMENT = 'PRICE_ADJUSTMENT', 'Price Adjustment'


class ProcurementDebitNote(models.Model):

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    debit_note_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='procurement_debit_notes',
    )

    # Procurement chain
    grn = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNote', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='debit_notes',
    )
    qc_inspection = models.ForeignKey(
        'quality_control.QCInspection', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='debit_notes',
    )
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='debit_notes',
    )
    supplier = models.ForeignKey(
        'supplier_management.Vendor', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='procurement_debit_notes',
    )
    # Payable that this debit note reduces
    purchase_payable = models.ForeignKey(
        'procurement.PurchasePayableRecord', null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='debit_notes',
    )

    reason_type = models.CharField(
        max_length=20, null=False, blank=False,
        choices=DebitNoteReasonType.choices,
        default=DebitNoteReasonType.RETURN,
    )

    # Financial summary (base currency)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    total_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_debit_notes',
    )
    exchange_rate = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    total_amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=DebitNoteStatus.choices,
        default=DebitNoteStatus.DRAFT,
    )

    # GL references
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_debit_notes',
        help_text='Auto-created journal entry (Dr AP / Cr Inventory) on Debit Note posting',
    )
    ap_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_debit_notes',
        help_text='Snapshot of the AP account debited at posting time',
    )

    is_system_created = models.BooleanField(default=True)

    remarks = models.TextField(null=True, blank=True)

    # Rejection (of the debit note document itself)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_procurement_debit_notes',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_procurement_debit_notes',
    )

    class Meta:
        verbose_name = 'Procurement Debit Note'
        verbose_name_plural = 'Procurement Debit Notes'
        ordering = ['-created_at', '-debit_note_no']
        indexes = [
            models.Index(fields=['debit_note_no']),
            models.Index(fields=['status']),
            models.Index(fields=['grn']),
            models.Index(fields=['supplier']),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and not self.debit_note_no:
            self.debit_note_no = self._generate_debit_note_no()
        super().save(*args, **kwargs)

    def _generate_debit_note_no(self):
        """Generate Debit Note number: {company_short_name}-PDN-{YYMMDD}-{serial}.

        PDN, not DN: DN is the sales delivery note's code, so a purchase debit note and a delivery
        could otherwise carry the same number. Notes numbered before the change keep their DN number.
        """
        date_str = timezone.now().strftime('%y%m%d')

        company_short_name = 'TCL'
        snapshot = (
            CompanyModelSnapShot.objects
            .filter(pk=self.company_id)
            .values('company_short_name', 'company_name')
            .first()
        )
        if snapshot:
            company_short_name = (
                snapshot['company_short_name'] or snapshot['company_name'] or 'TCL'
            )

        prefix = f'{company_short_name}-PDN-'
        last = (
            ProcurementDebitNote.objects
            .filter(debit_note_no__startswith=prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.debit_note_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Debit Note: {self.debit_note_no} | {self.get_status_display()} | {self.total_amount_base}"


class ProcurementDebitNoteLineItem(models.Model):

    debit_note = models.ForeignKey(
        ProcurementDebitNote, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    qc_line = models.ForeignKey(
        'quality_control.QCInspectionLine', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='debit_note_line_items',
    )
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='debit_note_line_items',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='debit_note_line_items',
    )

    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    line_total = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    # How posting split this line (base currency). NULL on lines posted before the split existed,
    # which debited GR-IR with the whole stock value.
    clearing_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Dr GR-IR clearing: the not-yet-billed part, at what the receipt credited',
    )
    ap_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Dr supplier AP: the already-billed part, net of the VAT/AIT reversed below',
    )
    vat_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Cr input VAT reclaimed on the billed part',
    )
    ait_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Dr AIT payable released on the billed part',
    )
    variance_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text='Stock value not recoverable from the supplier (landed cost etc.): +Dr / −Cr loss',
    )
    # [{vendor_bill, bill_line, quantity, amount (bill currency), amount_base}] — the posted bills
    # this line credits.
    bill_credits = models.JSONField(null=True, blank=True)

    class Meta:
        verbose_name = 'Procurement Debit Note Line Item'
        verbose_name_plural = 'Procurement Debit Note Line Items'
        ordering = ['debit_note', 'line_no']
        unique_together = [['debit_note', 'line_no']]

    def __str__(self):
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {item_name} | {self.quantity} × {self.unit_cost}"
