import uuid
from django.db import models
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class PayableStatus(models.TextChoices):
    OUTSTANDING = 'OUTSTANDING', 'Outstanding'
    PARTIALLY_PAID = 'PARTIALLY_PAID', 'Partially Paid'
    FULLY_PAID = 'FULLY_PAID', 'Fully Paid'
    REVERSED = 'REVERSED', 'Reversed'


class ProcurementAccountingConfig(models.Model):
    """
    One-per-company configuration for GRN accounting integration.
    Stores the default GL account to credit on GRN approval (Accounts Payable)
    and the PURCHASE journal to use for auto-posted GRN entries.
    """

    company = models.OneToOneField(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='procurement_accounting_config',
    )
    default_ap_account = models.ForeignKey(
        'accounting.Account', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='procurement_ap_config',
        help_text='Accounts Payable GL account (LIABILITY) credited on every GRN approval.',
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
            'Optional override account credited on a Debit Note. If unset, the '
            "item category's inventory account is credited (symmetric with GRN receipt)."
        ),
    )
    rejected_goods_loss_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='procurement_scrap_config',
        help_text='Expense account debited when QC-rejected goods are scrapped / written off.',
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
        'supplier_management.Supplier', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='purchase_payable_records',
    )

    # Financial summary
    gross_amount = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Sum of accepted line totals (qty × unit_price, before tax)',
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
        help_text='Total payable = gross + tax + landed costs',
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
    tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0)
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
