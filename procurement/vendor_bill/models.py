"""
Vendor Bill / GRNI (Goods Receive Note Invoice) models
======================================================
A Vendor Bill captures the supplier's actual invoice and runs a three-way match
(PO ↔ GRN ↔ Invoice) before posting to the real Accounts Payable account.

Two-account / GR-IR model (see ProcurementAccountingConfig):
  * GRN approval credits the GR-IR clearing ("dummy AP") account.
  * Vendor Bill posting debits that clearing account and credits the real AP,
    plus Input VAT (Dr) / AIT Payable (Cr) and a Purchase Price Variance line.

Lifecycle (signatory-driven, mirrors ProcurementDebitNote):
  DRAFT → PENDING_APPROVAL → POSTED            (+ REJECTED, REVERSED)

Models live in the procurement app (re-exported from procurement/models.py) so
they register under the single 'procurement' app label.
"""

import uuid
from decimal import Decimal
from django.db import models
from django.utils import timezone

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

_ZERO = Decimal('0')


class BillStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    POSTED = 'POSTED', 'Posted'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class BillPaymentStatus(models.TextChoices):
    OUTSTANDING = 'OUTSTANDING', 'Outstanding'
    PARTIALLY_PAID = 'PARTIALLY_PAID', 'Partially Paid'
    FULLY_PAID = 'FULLY_PAID', 'Fully Paid'


class MatchStatus(models.TextChoices):
    MATCHED = 'MATCHED', 'Matched'
    VARIANCE = 'VARIANCE', 'Variance (within tolerance)'
    EXCEPTION = 'EXCEPTION', 'Exception (over tolerance)'


class BillType(models.TextChoices):
    GOODS = 'GOODS', 'Goods (clears GR-IR / supplier AP)'
    FREIGHT = 'FREIGHT', 'Freight / Landed cost (clears Landed-Cost clearing)'


class ChargeType(models.TextChoices):
    GOODS = 'GOODS', 'Goods'
    FREIGHT = 'FREIGHT', 'Freight / Transport'
    HANDLING = 'HANDLING', 'Loading / Handling'


class VendorBill(models.Model):
    """
    Supplier invoice verified through a three-way match and posted to real AP.
    User-created (is_system_created=False) — unlike the system-generated payable
    and debit-note records.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Auto-generated on first save: {company_short_name}-BILL-{YYMMDD}-{serial}
    bill_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    bill_type = models.CharField(
        max_length=20, null=False, blank=False,
        choices=BillType.choices, default=BillType.GOODS,
        help_text='GOODS clears the GR-IR/supplier AP; FREIGHT clears the landed-cost accrual.',
    )

    # Supplier's own commercial document identity
    supplier_invoice_no = models.CharField(null=False, blank=False, max_length=100)
    supplier_invoice_date = models.DateField(null=False, blank=False)
    supplier_invoice_received_date = models.DateField(null=True, blank=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bills',
    )

    # Anchor PO — all GRNs/lines on a bill belong to this PO/supplier
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bills',
    )
    supplier = models.ForeignKey(
        'supplier_management.Vendor', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bills',
    )
    # GR-IR clearing records (one per billed GRN) this bill reconciles
    payable_records = models.ManyToManyField(
        'procurement.PurchasePayableRecord', blank=True,
        related_name='vendor_bills',
        help_text='GR-IR clearing records (PurchasePayableRecord) settled by this bill.',
    )

    status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=BillStatus.choices, default=BillStatus.DRAFT,
    )
    match_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=MatchStatus.choices, default=MatchStatus.MATCHED,
    )

    # Financial summary (document / purchase currency)
    gross_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Sum of line gross (billed_qty × invoice_unit_price), before discount/tax',
    )
    discount_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    ait_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Withholding tax (AIT) deducted from the supplier payment',
    )
    adjustment_added_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Σ ADD bill adjustments carried from the PO',
    )
    adjustment_deducted_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Σ DEDUCT bill adjustments carried from the PO',
    )
    other_charges = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Unplanned charges not on the PO — posted to purchase price variance',
    )
    total_payable = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text=(
            'gross − discount + vat − ait + adjustments added − adjustments deducted + '
            'other_charges (amount owed to supplier)'
        ),
    )
    price_variance_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Net invoice-vs-PO price variance (purchase currency). +ve unfavorable.',
    )

    # Currency
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='vendor_bills',
    )
    exchange_rate = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    total_payable_base = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='total_payable converted to base currency',
    )

    # Settlement: payments allocated to this bill, supplier credits (debit notes on goods already
    # billed), and advances / AP credits used against it through posted Vendor Adjustments.
    # Open amount = total_payable − settled_amount − credited_amount − advance_adjusted_amount.
    settled_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    credited_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Debit notes posted against goods on this bill (bill currency)',
    )
    advance_adjusted_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='AP settled by advances / supplier credits through posted Vendor Adjustments',
    )
    # A disputed bill stays payable but is skipped by oldest-first (FIFO) allocation.
    payment_hold = models.BooleanField(default=False, db_default=False)
    hold_reason = models.TextField(blank=True, default='', db_default='')
    payment_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=BillPaymentStatus.choices, default=BillPaymentStatus.OUTSTANDING,
    )

    # GL references (set on posting)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='vendor_bills',
        help_text='Auto-created journal entry (Dr Clearing+VAT / Cr AP+AIT+PPV) on posting',
    )
    ap_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='vendor_bill_ap',
        help_text='Snapshot of the real AP account credited at posting time',
    )
    clearing_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='vendor_bill_clearing',
        help_text='Snapshot of the GR-IR clearing account debited at posting time',
    )

    is_system_created = models.BooleanField(default=False)

    remarks = models.TextField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_vendor_bills',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_vendor_bills',
    )

    class Meta:
        verbose_name = 'Vendor Bill'
        verbose_name_plural = 'Vendor Bills'
        ordering = ['-created_at', '-bill_no']
        indexes = [
            models.Index(fields=['bill_no']),
            models.Index(fields=['status']),
            models.Index(fields=['supplier']),
            models.Index(fields=['purchase_order']),
            models.Index(fields=['created_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['supplier', 'supplier_invoice_no'],
                name='unique_supplier_invoice_no_per_supplier',
            )
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and not self.bill_no:
            self.bill_no = self._generate_bill_no()
        super().save(*args, **kwargs)

    def _generate_bill_no(self):
        """Generate Vendor Bill number: {company_short_name}-BILL-{YYMMDD}-{serial}."""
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

        prefix = f'{company_short_name}-BILL-'
        last = (
            VendorBill.objects
            .filter(bill_no__startswith=prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.bill_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1
        return f'{prefix}{date_str}-{serial}'

    @property
    def covered_amount(self):
        """Everything that has reduced what the bill owes: payments, debit notes, adjustments."""
        return ((self.settled_amount or _ZERO) + (self.credited_amount or _ZERO)
                + (self.advance_adjusted_amount or _ZERO))

    @property
    def open_amount(self):
        return max(_ZERO, (self.total_payable or _ZERO) - self.covered_amount)

    @property
    def excess_amount(self):
        """How far payments + credits went past the bill (the supplier now owes this back)."""
        return max(_ZERO, self.covered_amount - (self.total_payable or _ZERO))

    def __str__(self):
        return f"Vendor Bill: {self.bill_no} | {self.get_status_display()} | {self.total_payable_base}"


class VendorBillLineItem(models.Model):
    """One bill line per billed GRN line — carries the three-way match snapshots."""

    vendor_bill = models.ForeignKey(
        VendorBill, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)
    charge_type = models.CharField(
        max_length=20, null=False, blank=False,
        choices=ChargeType.choices, default=ChargeType.GOODS,
        help_text='GOODS clears GR-IR; FREIGHT/HANDLING clear the landed-cost accrual.',
    )

    # Traceability
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bill_line_items',
    )
    po_line = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bill_line_items',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='vendor_bill_line_items',
    )

    # Match snapshots (purchase currency)
    po_unit_price = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    received_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Quantity received on the GRN line (snapshot at bill creation)',
    )
    clearing_unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, default=0,
        help_text='Goods-value unit cost the GRN booked to the GR-IR clearing (base currency)',
    )

    # Invoice values (purchase currency)
    billed_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    invoice_unit_price = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    # Tax codes (master source of rate + GL routing); percentage is a snapshot.
    vat_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True,
        on_delete=models.PROTECT, related_name='vendor_bill_lines_vat',
    )
    vat_percentage = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    ait_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True,
        on_delete=models.PROTECT, related_name='vendor_bill_lines_ait',
    )
    ait_percentage = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    ait_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    line_total = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='billed_qty × invoice_unit_price − discount (gross before tax)',
    )

    # What the PO says this billed quantity should carry (po_costing.bill_line_expected):
    # {"discount": "…", "adjustments": [{id, name, direction, in_item_cost, amount}]}.
    # NULL on lines created before PO-derived defaults existed.
    expected_breakdown = models.JSONField(null=True, blank=True)
    # GR-IR clearing this line debits when posted (base currency) — the billed share of what the
    # GRN line credited. NULL = legacy formula (billed qty × PO price × bill rate).
    clearing_amount_base = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)

    # Computed match results
    price_variance = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    quantity_variance = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    line_match_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=MatchStatus.choices, default=MatchStatus.MATCHED,
    )

    class Meta:
        verbose_name = 'Vendor Bill Line Item'
        verbose_name_plural = 'Vendor Bill Line Items'
        ordering = ['vendor_bill', 'line_no']
        unique_together = [['vendor_bill', 'line_no']]
        indexes = [
            models.Index(fields=['grn_line']),
            models.Index(fields=['po_line']),
        ]

    def __str__(self):
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {item_name} | {self.billed_quantity} × {self.invoice_unit_price}"


class VendorBillAdjustment(models.Model):
    """
    A PO adjustment as it appears on the supplier's bill — the billed share of it.

    ``expected_amount`` is the PO's share for the quantities billed (recomputed on every
    evaluation); ``amount`` is what the invoice actually says and defaults to expected. On
    posting, adjustments in item cost settle against GR-IR (any difference is price variance);
    the rest go to ProcurementAccountingConfig.other_po_charges_account.
    """

    vendor_bill = models.ForeignKey(
        VendorBill, null=False, blank=False,
        on_delete=models.CASCADE, related_name='adjustments',
    )
    po_adjustment = models.ForeignKey(
        'procurement.PurchaseOrderAdjustment', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='bill_adjustments',
    )
    sequence = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=200)
    direction = models.CharField(max_length=10, choices=[('ADD', 'Add'), ('DEDUCT', 'Deduct')])
    in_item_cost = models.BooleanField(default=True)
    expected_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    amount_overridden = models.BooleanField(
        default=False,
        help_text='True once a user typed an amount; it then stops following expected_amount.',
    )

    class Meta:
        verbose_name = 'Vendor Bill Adjustment'
        verbose_name_plural = 'Vendor Bill Adjustments'
        ordering = ['vendor_bill', 'sequence', 'id']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gte=0), name='vendor_bill_adjustment_amount_non_negative',
            ),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.direction == 'ADD' else -self.amount

    def __str__(self):
        sign = '+' if self.direction == 'ADD' else '−'
        return f"{sign} {self.name}: {self.amount}"
