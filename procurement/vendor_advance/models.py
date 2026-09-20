"""
Vendor advances, supplier credits and the adjustments that use them against bills
=================================================================================

A **vendor credit** is money the supplier owes back to us in kind — an amount we can use to
settle a later bill instead of paying cash. Two kinds exist because they sit in different GL
accounts, and that decides whether using one needs a voucher:

  ADVANCE    Paid before the supplier billed (mobilization, PO advance). The payment debited the
             SUPPLIER ADVANCE asset account (ProcurementAccountingConfig.supplier_advance_account).
             Using it on a bill needs a voucher: Dr AP [bill's cost center] / Cr Supplier Advance.

  AP_CREDIT  Already a debit sitting inside supplier AP — a debit note larger than what the bill
             still owed, or (legacy) the unallocated remainder of a payment. Using it on a bill
             moves nothing in the GL (both sides are the same AP account for the same supplier);
             the adjustment only matches the two documents.

A **VendorAdjustment** is the maker-checker document that uses credits against posted bills:
DRAFT → SUBMITTED → APPROVED → POSTED (→ REVERSED), plus REJECTED / CANCELLED.

AIT: an advance that had AIT withheld when it was paid already paid the supplier's tax on that
value. When it is used against a bill that also withheld AIT, the bill's AIT on the covered part
is released (Dr AIT payable) so the tax is withheld once — see VendorAdjustmentService.

Models live in the procurement app (re-exported from procurement/models.py).
"""

import uuid
from decimal import Decimal

from django.db import models
from django.utils import timezone

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

_ZERO = Decimal('0')


class VendorCreditKind(models.TextChoices):
    ADVANCE = 'ADVANCE', 'Advance (Supplier Advance account)'
    AP_CREDIT = 'AP_CREDIT', 'Credit in AP (debit balance)'


class VendorCreditSource(models.TextChoices):
    PAYMENT = 'PAYMENT', 'Advance payment'
    OPENING = 'OPENING', 'Opening balance'
    DEBIT_NOTE_EXCESS = 'DEBIT_NOTE_EXCESS', 'Debit note beyond what the bill owed'
    PAYMENT_REMAINDER = 'PAYMENT_REMAINDER', 'Unallocated remainder of a payment (legacy)'


class VendorCreditStatus(models.TextChoices):
    OPEN = 'OPEN', 'Open'
    PARTIAL = 'PARTIAL', 'Partially used'
    CLOSED = 'CLOSED', 'Fully used'
    REVERSED = 'REVERSED', 'Reversed'
    VOID = 'VOID', 'Void (no longer owed)'


class VendorAdvance(models.Model):
    """One vendor credit (advance or AP credit) and how much of it has been used."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    advance_no = models.CharField(max_length=50, unique=True, blank=True)

    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='vendor_advances')
    supplier = models.ForeignKey('supplier_management.Vendor', on_delete=models.PROTECT,
                                 related_name='vendor_advances')

    kind = models.CharField(max_length=20, choices=VendorCreditKind.choices, default=VendorCreditKind.ADVANCE)
    source = models.CharField(max_length=30, choices=VendorCreditSource.choices)
    source_payment = models.ForeignKey(
        'payment_management.Payment', null=True, blank=True, on_delete=models.PROTECT,
        related_name='vendor_advances')
    source_bill = models.ForeignKey(
        'procurement.VendorBill', null=True, blank=True, on_delete=models.PROTECT,
        related_name='excess_credits', help_text='Bill whose debit notes went beyond what it owed.')
    # Idempotency key for system-created credits (backfill, opening import): never create twice.
    source_key = models.CharField(max_length=120, null=True, blank=True, unique=True)

    # Scope: a PO-tied advance only settles that PO's bills; a project-tied one that project's.
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder', null=True, blank=True, on_delete=models.PROTECT,
        related_name='vendor_advances')
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True, on_delete=models.PROTECT,
        related_name='vendor_advances')
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Cost center the advance was debited on; using it credits the same one.')

    currency = models.ForeignKey('accounting.Currency', on_delete=models.PROTECT, related_name='+')
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal('1'))
    advance_date = models.DateField(db_index=True)

    # Amounts in the credit's currency. `amount` is gross: for an advance it includes any AIT
    # withheld at payment (that tax was paid on the supplier's behalf, so it counts as paid).
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    ait_withheld = models.DecimalField(max_digits=18, decimal_places=3, default=0, db_default=0)
    ait_released = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Bill AIT released against this advance so far (never above ait_withheld).')
    adjusted_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, db_default=0)
    refunded_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, db_default=0)

    status = models.CharField(max_length=15, choices=VendorCreditStatus.choices,
                              default=VendorCreditStatus.OPEN, db_index=True)

    ledger_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='GL account holding this credit: Supplier Advance (ADVANCE) or AP (AP_CREDIT).')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Opening-balance voucher (only for OPENING advances).')

    over_cap_reason = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')

    class Meta:
        ordering = ['advance_date', 'created_at']
        indexes = [
            models.Index(fields=['company', 'supplier', 'status']),
            models.Index(fields=['purchase_order']),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gte=0), name='vendor_advance_amount_non_negative'),
        ]

    def __str__(self):
        return f"{self.advance_no} | {self.get_kind_display()} | {self.amount} | {self.status}"

    @property
    def balance(self):
        """What is still available to use or refund."""
        return max(_ZERO, (self.amount or _ZERO) - (self.adjusted_amount or _ZERO) - (self.refunded_amount or _ZERO))

    def refresh_status(self, save=True):
        if self.status in (VendorCreditStatus.REVERSED, VendorCreditStatus.VOID):
            return self.status
        used = (self.adjusted_amount or _ZERO) + (self.refunded_amount or _ZERO)
        if self.amount and used >= self.amount:
            status = VendorCreditStatus.CLOSED
        elif used > _ZERO:
            status = VendorCreditStatus.PARTIAL
        else:
            status = VendorCreditStatus.OPEN
        if status != self.status:
            self.status = status
            if save:
                self.save(update_fields=['status'])
        return status

    def save(self, *args, **kwargs):
        if self._state.adding and not self.advance_no:
            self.advance_no = _next_number(VendorAdvance, 'advance_no', self.company_id, 'ADV')
        super().save(*args, **kwargs)


class AdjustmentStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    SUBMITTED = 'SUBMITTED', 'Submitted'
    APPROVED = 'APPROVED', 'Approved'
    POSTED = 'POSTED', 'Posted'
    REVERSED = 'REVERSED', 'Reversed'
    REJECTED = 'REJECTED', 'Rejected'
    CANCELLED = 'CANCELLED', 'Cancelled'


# Adjustments not yet posted hold (reserve) the credit and bill amounts they name.
IN_FLIGHT_ADJUSTMENT_STATUSES = (AdjustmentStatus.DRAFT, AdjustmentStatus.SUBMITTED, AdjustmentStatus.APPROVED)


class VendorAdjustment(models.Model):
    """Uses a supplier's advances / credits against their posted bills (maker-checker)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    adjustment_no = models.CharField(max_length=50, unique=True, blank=True)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='vendor_adjustments')
    supplier = models.ForeignKey('supplier_management.Vendor', on_delete=models.PROTECT,
                                 related_name='vendor_adjustments')
    adjustment_date = models.DateField(db_index=True)
    status = models.CharField(max_length=15, choices=AdjustmentStatus.choices,
                              default=AdjustmentStatus.DRAFT, db_index=True)
    narration = models.TextField(blank=True, default='')
    # Created by the system when a bill posted and the supplier had usable advances.
    is_system_suggested = models.BooleanField(default=False)
    suggested_for_bill = models.ForeignKey(
        'procurement.VendorBill', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    journal_entry = models.ForeignKey('accounting.JournalEntry', null=True, blank=True,
                                      on_delete=models.PROTECT, related_name='+')
    reversal_entry = models.ForeignKey('accounting.JournalEntry', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='+')

    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')
    submitted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='+')
    approved_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='+')
    rejection_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Vendor Adjustment'
        verbose_name_plural = 'Vendor Adjustments'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'supplier', 'status'])]

    def __str__(self):
        return f"{self.adjustment_no} | {self.status}"

    @property
    def total_amount(self):
        return self.lines.aggregate(s=models.Sum('amount'))['s'] or _ZERO

    def save(self, *args, **kwargs):
        if self._state.adding and not self.adjustment_no:
            self.adjustment_no = _next_number(VendorAdjustment, 'adjustment_no', self.company_id, 'VADJ')
        super().save(*args, **kwargs)


class VendorAdjustmentLine(models.Model):
    """
    ``amount`` of one credit used against one bill. The bill's open amount drops by
    ``ap_settled`` = amount − ait_released (the rest releases the bill's duplicate AIT).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    adjustment = models.ForeignKey(VendorAdjustment, on_delete=models.CASCADE, related_name='lines')
    sequence = models.PositiveIntegerField(default=1)
    advance = models.ForeignKey(VendorAdvance, on_delete=models.PROTECT, related_name='adjustment_lines')
    vendor_bill = models.ForeignKey('procurement.VendorBill', on_delete=models.PROTECT,
                                    related_name='adjustment_lines')
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    ait_released = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    ap_settled = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    cost_center = models.ForeignKey('cost_center.CostCenter', null=True, blank=True,
                                    on_delete=models.PROTECT, related_name='+',
                                    help_text="Bill's AP cost center (snapshot at posting).")

    class Meta:
        ordering = ['adjustment', 'sequence', 'id']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='vendor_adjustment_line_amount_positive'),
        ]

    def __str__(self):
        return f"{self.amount} of {self.advance_id} → {self.vendor_bill_id}"


class VendorAdjustmentStatusHistory(models.Model):
    adjustment = models.ForeignKey(VendorAdjustment, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=15, choices=AdjustmentStatus.choices)
    to_status = models.CharField(max_length=15, choices=AdjustmentStatus.choices)
    action_note = models.TextField(blank=True, default='')
    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='+')

    class Meta:
        ordering = ['-acted_at']


def _next_number(model, field, company_id, kind):
    """{company_short}-{kind}-{YYMMDD}-{serial:05d} — same shape as payment numbers."""
    short = kind
    snapshot = CompanyModelSnapShot.objects.filter(pk=company_id).values(
        'company_short_name', 'company_name').first()
    if snapshot:
        short = (snapshot['company_short_name'] or snapshot['company_name'] or kind)[:6].upper()
    prefix = f"{short}-{kind}-{timezone.now().strftime('%y%m%d')}-"
    last = model.objects.filter(**{f'{field}__startswith': prefix}).order_by(f'-{field}').values_list(
        field, flat=True).first()
    serial = int(last.rsplit('-', 1)[-1]) + 1 if last else 1
    return f"{prefix}{serial:05d}"
