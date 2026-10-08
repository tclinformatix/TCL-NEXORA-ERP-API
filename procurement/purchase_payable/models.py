import uuid
from django.db import models
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class PayableStatus(models.TextChoices):
    OUTSTANDING = 'OUTSTANDING', 'Outstanding'
    PARTIALLY_PAID = 'PARTIALLY_PAID', 'Partially Paid'
    FULLY_PAID = 'FULLY_PAID', 'Fully Paid'
    BILLED = 'BILLED', 'Billed'
    REVERSED = 'REVERSED', 'Reversed'


class ProcurementAccountingConfig(models.Model):
    """
    One-per-company configuration for GRN + Vendor Bill accounting integration.

    Two-account / GR-IR model:
      * ``default_ap_account`` is the **GR-IR clearing / "dummy AP"** control account.
        GRN approval credits this account (Dr Inventory / Cr Clearing). It is NOT the
        real Accounts Payable — it represents goods received but not yet vendor-billed.
      * ``grni_ap_account`` is the **real Accounts Payable** (configured from Accounts).
        Vendor Bill posting debits the clearing account and credits the real AP, so the
        clearing balance nets to zero once every receipt has been invoiced.
    """

    company = models.OneToOneField(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='procurement_accounting_config',
    )
    default_ap_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_ap_config',
        help_text=(
            'ROLE = GR-IR CLEARING (goods received, not invoiced), a LIABILITY. Credited on every '
            'GRN approval and debited when the Vendor Bill is posted. This is NOT your real Accounts '
            'Payable — despite the field name, the real AP is grni_ap_account.'
        ),
    )
    default_grn_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_grn_config',
        help_text='PURCHASE category journal used for auto-posted GRN journal entries.',
    )

    # ── QC rejection accounting ──────────────────────────────────────────────
    debit_note_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_debit_note_config',
        help_text='Journal used for auto-posted supplier Debit Note entries (purchase returns).',
    )
    purchase_returns_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_returns_config',
        help_text=(
            'Not used for posting. Debit Notes always credit the item category\'s inventory '
            'account, so the inventory GL stays equal to the stock ledger. Kept for history.'
        ),
    )
    rejected_goods_loss_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_scrap_config',
        help_text='Expense account debited when QC-rejected goods are scrapped / written off.',
    )

    # ── Vendor Bill / GRNI (3-way match) accounting ──────────────────────────
    vendor_bill_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_vendor_bill_config',
        help_text='PURCHASE category journal used for auto-posted Vendor Bill journal entries.',
    )
    grni_ap_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_grni_ap_config',
        help_text=(
            'ROLE = REAL ACCOUNTS PAYABLE (the true supplier payable), a LIABILITY. Credited when a '
            'Vendor Bill is posted and debited when the supplier is paid. NOTE: despite the "grni" in '
            'the field name, this is the REAL AP — not the GR-IR clearing (that is default_ap_account).'
        ),
    )
    input_vat_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_input_vat_config',
        help_text='Recoverable Input VAT GL account (ASSET) debited on Vendor Bill posting.',
    )
    ait_payable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_ait_payable_config',
        help_text='Withholding tax (AIT) payable GL account (LIABILITY) credited on Vendor Bill posting.',
    )
    purchase_price_variance_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_ppv_config',
        help_text=(
            'Purchase Price Variance GL account. Debited (unfavorable) or credited '
            '(favorable) when the invoice price differs from the PO price within tolerance.'
        ),
    )
    other_po_charges_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_other_po_charges_config',
        help_text=(
            'PO charges and deductions that are NOT part of item cost (installation, admin fees, '
            'a rebate not tied to goods). Debited for charges / credited for deductions when the '
            'Vendor Bill posts. Required only when a bill carries such an adjustment.'
        ),
    )
    landed_cost_clearing_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_landed_clearing_config',
        help_text=(
            'Landed-cost (freight/handling) clearing control account. GRN approval credits '
            'it for the transport portion; a FREIGHT Vendor Bill (transporter) later debits '
            'it to clear the accrual. Falls back to default_ap_account when unset.'
        ),
    )
    supplier_advance_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_supplier_advance_config',
        help_text=(
            'ROLE = ADVANCE TO SUPPLIERS, an ASSET (supplier sub-ledger). Debited when a supplier is '
            'paid before billing (advance payment) and credited when that advance is adjusted against '
            'a posted Vendor Bill or refunded. Required only for advance payments.'
        ),
    )
    employee_purchase_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_employee_purchase_config',
        help_text=(
            'ROLE = EMPLOYEE PURCHASE CONTROL, an ASSET run as an imprest balance and MUST carry an '
            'EMPLOYEE sub-ledger policy. An advance to the buyer debits it; an employee-settled '
            'purchase credits it at receipt approval; a reimbursement debits it; excess advance '
            'returned credits it. A debit balance means the employee holds company money, a credit '
            'balance means the company owes the employee.'
        ),
    )
    price_tolerance_percentage = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text=(
            'Absolute % unit-price variance allowed on the three-way match before a bill '
            'line becomes an EXCEPTION that blocks submission (e.g. 5.000 for 5%).'
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Procurement Accounting Config'
        verbose_name_plural = 'Procurement Accounting Configs'

    def __str__(self):
        return f"Procurement Config: {getattr(self.company, 'company_name', 'N/A')}"


class PurchasePayableRecord(models.Model):
    """
    System-created payable record generated automatically when a GRN is approved.
    Tracks the full procurement chain (Requisition → PO → GRN → Supplier) for
    downstream AP settlement. Hidden from manual creation — is_system_created=True.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
    )

    # Full procurement chain for traceability
    grn = models.OneToOneField(
        'manage_material_recieve.GoodsReceiptNote', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payable_record',
    )
    purchase_order = models.ForeignKey(
        'procurement.PurchaseOrder', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payable_records',
    )
    requisition = models.ForeignKey(
        'procurement.RequisitionRaisedForPO', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='payable_records',
    )
    supplier = models.ForeignKey(
        'supplier_management.Vendor', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
    )

    # Financial summary
    gross_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Sum of accepted line totals (qty × unit_price, before tax)',
    )
    discount_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Share of PO line discounts in this receipt (base currency)',
    )
    adjustment_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Signed share of PO adjustments that are part of item cost (base currency)',
    )
    clearing_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text=(
            'GR-IR clearing credited by the GRN for the supplier\'s goods (base currency). '
            'Vendor Bills bill against this; the record is BILLED when billed_amount reaches it.'
        ),
    )
    tax_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
    )
    landed_cost_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Transport + load/unload costs capitalized into inventory',
    )
    total_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Accrued at receipt = clearing_amount + landed costs (tax excluded)',
    )
    currency = models.ForeignKey(
        'accounting.Currency', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
    )
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=6, default=1,
    )
    total_amount_base = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='total_amount converted to base currency',
    )

    settled_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Amount settled/paid so far (updated by payment processing)',
    )

    billed_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text=(
            'Goods value invoiced against this GR-IR clearing record by Vendor Bills. '
            'When it reaches clearing_amount the record is fully BILLED (clearing reconciled).'
        ),
    )
    billed_landed_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text=(
            'Landed-cost (freight/handling) value invoiced against the landed-cost clearing '
            'by FREIGHT Vendor Bills. Reconciles separately from billed_amount.'
        ),
    )

    status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=PayableStatus.choices,
        default=PayableStatus.OUTSTANDING,
    )

    # GL references
    ap_journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
        help_text='Auto-created journal entry (Dr Inventory / Cr AP) from GRN approval',
    )
    ap_account = models.ForeignKey(
        'accounting.Account', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
        help_text='Snapshot of the AP account used at time of GRN approval',
    )

    # Marks this as system-created (not manually entered)
    is_system_created = models.BooleanField(default=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_purchase_payable_records',
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_purchase_payable_records',
    )

    class Meta:
        verbose_name = 'Purchase Payable Record'
        verbose_name_plural = 'Purchase Payable Records'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['supplier']),
            models.Index(fields=['purchase_order']),
        ]

    def save(self, *args, **kwargs):
        # A record written without a clearing amount (an older code path, a seed script) cleared
        # GR-IR at its goods value — the same rule migration 0028 backfilled existing rows with.
        if self._state.adding and not self.clearing_amount and not self.discount_amount \
                and not self.adjustment_amount and self.gross_amount:
            self.clearing_amount = self.gross_amount
        super().save(*args, **kwargs)

    def __str__(self):
        grn_no = getattr(self.grn, 'grn_no', 'N/A') if self.grn_id else 'N/A'
        return f"Payable: {grn_no} | {self.get_status_display()} | {self.total_amount_base}"


class PurchasePayableLineItem(models.Model):
    """
    Line-level breakdown of a PurchasePayableRecord — one row per accepted GRN line.
    Provides item-level traceability from the payable back to the PO line.
    """

    payable_record = models.ForeignKey(
        PurchasePayableRecord, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payable_line_items',
    )
    po_line = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payable_line_items',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='payable_line_items',
    )

    accepted_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, default=0,
        help_text='Landed unit cost (PO price + proportional transport/handling)',
    )
    gross_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, db_default=0)
    adjustment_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='Signed share of PO adjustments in item cost',
    )
    clearing_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0, db_default=0,
        help_text='GR-IR clearing for this line (base currency)',
    )
    tax_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Total tax (VAT + AIT) proportional to received qty, for visibility',
    )
    vat_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    ait_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    landed_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    line_total = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    class Meta:
        verbose_name = 'Purchase Payable Line Item'
        verbose_name_plural = 'Purchase Payable Line Items'
        ordering = ['payable_record', 'line_no']
        unique_together = [['payable_record', 'line_no']]

    def __str__(self):
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {item_name} | {self.accepted_quantity} × {self.unit_cost}"
