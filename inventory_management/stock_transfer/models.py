import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
# Reuse the single provenance-basis enum rather than redefining it, so material issue and
# stock transfer speak the same language about how a GRN link was established.
from inventory_management.material_issue.models import SourceLinkBasis

_ZERO = Decimal('0')


class StockTransferStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    REVERSED = 'REVERSED', 'Reversed'


class StockTransfer(models.Model):
    """
    Moves AVAILABLE stock from one warehouse to another within the same company.
    Value is preserved at the source weighted-average cost (no net GL impact — the
    inventory account total is unchanged; only the per-warehouse subledger shifts).
    Signatory-approved, mirroring the GRN / Material Issue lifecycle.
    """

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False,
    )
    transfer_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_transfers',
    )

    source_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_transfers_out',
    )
    destination_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_transfers_in',
    )

    status = models.CharField(
        max_length=30, null=False, blank=False,
        choices=StockTransferStatus.choices,
        default=StockTransferStatus.DRAFT,
    )

    transfer_date = models.DateField(null=False, blank=False)
    transferred_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='initiated_stock_transfers',
    )
    reason = models.TextField(null=True, blank=True)

    # Approval
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_stock_transfers',
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Rejection
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rejected_stock_transfers',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Total value moved (base currency)
    transfer_value_base = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
    )

    # Auto-posted warehouse-reclassification voucher (Dr Inventory·dest / Cr Inventory·source).
    # Net GL is zero; the value moves in the per-warehouse sub-ledger.
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='stock_transfers',
    )

    # Demand governance: the approved requisition this transfer fulfils. Required (validated
    # at submit) when the destination warehouse belongs to a project — the transfer DELIVERS
    # material against the requisition's from_store -> to_store demand. Fulfilment only: it
    # updates the requisition's transfer axis, not budget/WIP (that stays at Material Issue).
    requisition = models.ForeignKey(
        'requisition_management.Requisition', null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='stock_transfers',
    )

    is_reversed = models.BooleanField(default=False)
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='reversals',
    )

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_stock_transfers',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_stock_transfers',
    )

    class Meta:
        app_label = 'stock_transfer'
        verbose_name = 'Stock Transfer'
        verbose_name_plural = 'Stock Transfers'
        ordering = ['-created_at', '-transfer_no']
        indexes = [
            models.Index(fields=['transfer_no']),
            models.Index(fields=['status']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['source_warehouse']),
            models.Index(fields=['destination_warehouse']),
            models.Index(fields=['transfer_date']),
        ]

    def clean(self):
        errors = {}

        if self.transfer_date and self.transfer_date > timezone.now().date():
            errors['transfer_date'] = 'Transfer Date cannot be in the future.'

        if self.source_warehouse_id and self.destination_warehouse_id and \
                self.source_warehouse_id == self.destination_warehouse_id:
            errors['destination_warehouse'] = (
                'Source and destination warehouses must be different.'
            )
        if self.status == StockTransferStatus.APPROVED and not self.approved_by_id:
            errors['approved_by'] = 'Approved by must be set when approving a transfer.'
        if self.status == StockTransferStatus.REJECTED:
            if not self.rejection_reason:
                errors['rejection_reason'] = 'A rejection reason is required when rejecting.'
            if not self.rejected_by_id:
                errors['rejected_by'] = 'Rejected by must be set when rejecting.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.transfer_no:
            self.transfer_no = self._generate_transfer_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_transfer_no(self):
        date_str = timezone.now().strftime('%y%m%d')
        company_short_name = 'TCL'
        if self.company_id:
            company_short_name = (
                self.company.company_short_name or self.company.company_name or 'TCL'
            )
        prefix = f'{company_short_name}-ST-'
        last = (
            StockTransfer.objects
            .filter(transfer_no__startswith=prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.transfer_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1
        return f'{prefix}{date_str}-{serial}'

    def __str__(self):
        return f"Stock Transfer: {self.transfer_no} | Status: {self.get_status_display()}"


class StockTransferLineItem(models.Model):

    stock_transfer = models.ForeignKey(
        StockTransfer, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )
    line_no = models.PositiveIntegerField(null=False, blank=False, default=1)

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_transfer_lines',
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Quantity moved, in the item base UoM (ledger unit).',
    )
    # UoM-of-entry — kept for audit when captured in a non-base unit; `quantity` is the
    # base-UoM result of the conversion.
    entered_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
    )
    entered_uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_transfer_lines',
    )
    # Optional bins: pick from source_bin, put away into destination_bin. NULL = default bucket.
    source_bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_transfer_source_lines',
    )
    destination_bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_transfer_destination_lines',
    )
    # Batch/lot moved (batch-tracked items): explicit or FEFO-picked at the source; the
    # same batch is received at the destination. NULL for non-batch-tracked items.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_transfer_lines',
    )
    # Valuation snapshot — set at approval from the source warehouse weighted-average cost
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    # Receipt provenance — "which GRN did the transferred units come from?". Derived at
    # approval from the cost layers the withdrawal actually consumed (FIFO) or the batch's
    # receipt; commingled weighted-average stock stays UNTRACEABLE (never guessed). Holds
    # the DOMINANT GRN line; `sources` carries the full per-receipt split. Mirrors
    # material_issue's provenance model.
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_transfer_lines',
    )
    purchase_order_line = models.ForeignKey(
        'procurement.PurchaseOrderLineItems', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_transfer_lines',
    )
    source_link_basis = models.CharField(
        max_length=20, null=False, blank=False,
        choices=SourceLinkBasis.choices,
        default=SourceLinkBasis.UNTRACEABLE,
        help_text='How the grn_line link was established (audit of the provenance itself).',
    )

    # Demand fulfilment: the requisition line this transfer line delivers against. Drives the
    # requisition's transferred_quantity / transfer_status at approval. Distinct from the
    # GRN provenance above (where the stock CAME from vs which demand it fulfils).
    requisition_line = models.ForeignKey(
        'requisition_management.RequisitionLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_transfer_lines',
    )

    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_stock_transfer_lines',
    )
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_stock_transfer_lines',
    )

    class Meta:
        app_label = 'stock_transfer'
        verbose_name = 'Stock Transfer Line Item'
        verbose_name_plural = 'Stock Transfer Line Items'
        ordering = ['stock_transfer', 'line_no']
        unique_together = [['stock_transfer', 'line_no']]
        indexes = [
            models.Index(fields=['stock_transfer', 'line_no']),
            models.Index(fields=['item']),
        ]

    def clean(self):
        if (self.quantity or _ZERO) <= _ZERO:
            raise ValidationError({'quantity': 'Transfer quantity must be greater than zero.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        transfer_no = self.stock_transfer.transfer_no if self.stock_transfer_id else 'N/A'
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {transfer_no} | {item_name} — Qty: {self.quantity}"


class StockTransferLineSource(models.Model):
    """
    The receipt-level split of a single transfer line — the exact answer to "which GRN
    supplied the units this transfer moved, and how many". A FIFO withdrawal of 100 units
    may take 60 from one GRN's cost layer and 40 from the next; `StockTransferLineItem`
    carries only the dominant GRN line, this table carries the full breakdown.

    Written once at approval by `stock_transfer_source_service.stamp_sources` and never
    amended — a reversal leaves these rows intact as the record of what was moved. Rows
    exist only where provenance is knowable; commingled weighted-average stock produces
    none (the line is marked UNTRACEABLE instead). Mirrors MaterialIssueLineSource.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    line = models.ForeignKey(
        StockTransferLineItem, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='sources',
    )
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_transfer_line_sources',
    )

    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
        help_text='Quantity drawn from this receipt, in the item base UoM.',
    )
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Unit cost of the layer/receipt this portion came from.',
    )
    basis = models.CharField(
        max_length=20, null=False, blank=False,
        choices=SourceLinkBasis.choices,
        default=SourceLinkBasis.UNTRACEABLE,
    )

    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)

    class Meta:
        app_label = 'stock_transfer'
        verbose_name = 'Stock Transfer Line Source'
        verbose_name_plural = 'Stock Transfer Line Sources'
        ordering = ['line', '-quantity']
        indexes = [
            models.Index(fields=['line']),
            models.Index(fields=['grn_line']),
        ]

    def __str__(self):
        return f"{self.quantity} from GRN line {self.grn_line_id}"
