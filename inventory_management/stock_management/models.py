import uuid
from django.db import models
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from inventory_management.warehouse_management.models import Warehouse

_ZERO = 0


class StockStatus(models.TextChoices):
    """
    Quality state of a stock quantity. Only AVAILABLE stock is consumable
    (issues / requisitions / transfers). QUARANTINE holds goods received but
    not yet QC-dispositioned. REJECTED stages goods pending return/scrap.
    """
    AVAILABLE = 'AVAILABLE', 'Available'
    QUARANTINE = 'QUARANTINE', 'Quarantine (QC Hold)'
    REJECTED = 'REJECTED', 'Rejected'


class StockMovementType(models.TextChoices):
    PURCHASE_RECEIPT = 'PURCHASE_RECEIPT', 'Purchase Receipt'
    REVERSAL_RECEIPT = 'REVERSAL_RECEIPT', 'Reversal of Purchase Receipt'
    SALES_ISSUE = 'SALES_ISSUE', 'Sales Issue'
    SALES_RETURN = 'SALES_RETURN', 'Sales Return'
    INTERNAL_TRANSFER_IN = 'INTERNAL_TRANSFER_IN', 'Internal Transfer In'
    INTERNAL_TRANSFER_OUT = 'INTERNAL_TRANSFER_OUT', 'Internal Transfer Out'
    # Material issue / consumption (warehouse → project / cost center)
    MATERIAL_ISSUE_OUT = 'MATERIAL_ISSUE_OUT', 'Material Issue — Out of Available'
    MATERIAL_ISSUE_REVERSAL = 'MATERIAL_ISSUE_REVERSAL', 'Material Issue Reversal — Back to Available'
    ADJUSTMENT_IN = 'ADJUSTMENT_IN', 'Adjustment In'
    ADJUSTMENT_OUT = 'ADJUSTMENT_OUT', 'Adjustment Out'
    # Value-only write-down: reduces the bucket's carried value without moving any
    # quantity (QC conditional price adjustment). Kept distinct from ADJUSTMENT_OUT so
    # consumption reporting never mistakes a revaluation for a physical issue, and so
    # the GL-reconciliation signed-value rule can read the direction off the type.
    VALUE_ADJUSTMENT_OUT = 'VALUE_ADJUSTMENT_OUT', 'Value Adjustment (write-down, no quantity)'
    OPENING_STOCK = 'OPENING_STOCK', 'Opening Stock'
    # Direct receipt of a requisition's general (non-budget) items into AVAILABLE (no PO, no QC)
    REQUISITION_RECEIPT = 'REQUISITION_RECEIPT', 'General Items Receipt from Requisition'
    REVERSAL_REQUISITION_RECEIPT = 'REVERSAL_REQUISITION_RECEIPT', 'Reversal of General Items Receipt'
    # QC-driven movements (receive-to-quarantine → disposition)
    QC_RECEIPT_QUARANTINE = 'QC_RECEIPT_QUARANTINE', 'GRN Receipt into Quarantine'
    QC_RELEASE_OUT = 'QC_RELEASE_OUT', 'QC Release — Out of Quarantine'
    QC_RELEASE_IN = 'QC_RELEASE_IN', 'QC Release — Into Available'
    QC_REJECT_OUT = 'QC_REJECT_OUT', 'QC Reject — Withdrawn for Return'
    QC_SCRAP_OUT = 'QC_SCRAP_OUT', 'QC Reject — Withdrawn for Scrap'
    # Sales delivery cancelled after posting / a posted sales return undone
    SALES_ISSUE_REVERSAL = 'SALES_ISSUE_REVERSAL', 'Sales Issue Reversal — Back to Available'
    SALES_RETURN_REVERSAL = 'SALES_RETURN_REVERSAL', 'Sales Return Reversal'
    # Production: components consumed into WIP, unused components returned, outputs received
    PRODUCTION_ISSUE = 'PRODUCTION_ISSUE', 'Production Issue — Components to WIP'
    PRODUCTION_RETURN = 'PRODUCTION_RETURN', 'Production Return — Unused Components'
    PRODUCTION_RECEIPT = 'PRODUCTION_RECEIPT', 'Production Receipt — Finished Goods'
    BYPRODUCT_RECEIPT = 'BYPRODUCT_RECEIPT', 'Production Receipt — Co/By-product'
    SCRAP_RECEIPT = 'SCRAP_RECEIPT', 'Production Receipt — Recoverable Scrap'
    PRODUCTION_RECEIPT_REVERSAL = 'PRODUCTION_RECEIPT_REVERSAL', 'Production Receipt Reversal'


class InventoryStockLedger(models.Model):
    """
    Immutable append-only ledger of every stock movement.
    Each row is a single line: either in or out, never both.
    running_quantity and running_value are cumulative after this entry
    for the (item, warehouse) combination.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    movement_type = models.CharField(
        max_length=30, null=False, blank=False,
        choices=StockMovementType.choices,
    )

    # Quality bucket this movement affects. Receipt lands in QUARANTINE; QC
    # disposition reclassifies to AVAILABLE or withdraws from QUARANTINE.
    stock_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=StockStatus.choices,
        default=StockStatus.AVAILABLE,
        help_text='Quality bucket affected by this movement',
    )

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    warehouse = models.ForeignKey(
        Warehouse,
        null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    # Optional bin/location within the warehouse. NULL = warehouse-level (un-binned)
    # default bucket — keeps every pre-bin movement valid and unchanged.
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    # Optional batch/lot for batch-tracked items. NULL = non-batch-tracked default.
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )

    date = models.DateField(null=False, blank=False)

    # Only one of these will be > 0 per entry
    quantity_in = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Quantity entering stock (e.g. receipt, return, adjustment in)',
    )
    quantity_out = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Quantity leaving stock (e.g. issue, transfer out, adjustment out)',
    )

    # Valuation
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Landed cost per unit (IAS 2: includes proportional transport/handling)',
    )
    total_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='quantity_in (or out) × unit_cost in base currency',
    )

    # Running balance after this entry for (item, warehouse)
    running_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
    )
    running_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Running inventory value in base currency after this entry',
    )

    # Source document links
    grn = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNote', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='inventory_stock_ledger_entries',
    )

    # Material Issue source links (outbound consumption to project / cost center)
    material_issue = models.ForeignKey(
        'material_issue.MaterialIssue', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    material_issue_line = models.ForeignKey(
        'material_issue.MaterialIssueLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )

    # Stock Transfer source links (inter-warehouse movement)
    stock_transfer = models.ForeignKey(
        'stock_transfer.StockTransfer', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    stock_transfer_line = models.ForeignKey(
        'stock_transfer.StockTransferLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )

    # Stock Adjustment source links (write-on / write-off, incl. physical-count variance)
    stock_adjustment = models.ForeignKey(
        'stock_adjustment.StockAdjustment', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    stock_adjustment_line = models.ForeignKey(
        'stock_adjustment.StockAdjustmentLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )

    # Opening Stock source links (go-live initial load)
    opening_stock = models.ForeignKey(
        'opening_stock.OpeningStock', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    opening_stock_line = models.ForeignKey(
        'opening_stock.OpeningStockLineItem', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    # Sales delivery source links
    delivery = models.ForeignKey(
        'delivery.Delivery', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    delivery_line = models.ForeignKey(
        'delivery.DeliveryLine', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    # Sales return source links
    sales_return = models.ForeignKey(
        'sales_return.SalesReturn', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    sales_return_line = models.ForeignKey(
        'sales_return.SalesReturnLine', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    # Production source links
    production_issue = models.ForeignKey(
        'production_execution.ProductionIssue', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    production_issue_line = models.ForeignKey(
        'production_execution.ProductionIssueLine', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    production_receipt = models.ForeignKey(
        'production_execution.ProductionReceipt', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )
    production_receipt_line = models.ForeignKey(
        'production_execution.ProductionReceiptLine', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_ledger_entries',
    )

    # Reversal tracking — original entry is kept intact
    is_reversal = models.BooleanField(default=False)
    reversal_of = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='reversals',
    )

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='created_stock_ledger_entries',
    )

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Inventory Stock Ledger Entry'
        verbose_name_plural = 'Inventory Stock Ledger Entries'
        ordering = ['item', 'warehouse', 'date', 'created_at']
        indexes = [
            models.Index(fields=['item', 'warehouse']),
            models.Index(fields=['item', 'warehouse', 'stock_status']),
            models.Index(fields=['grn']),
            models.Index(fields=['date']),
            models.Index(fields=['movement_type']),
            models.Index(fields=['is_reversal']),
        ]

    def clean(self):
        errors = {}
        if self.quantity_in < 0:
            errors['quantity_in'] = 'Quantity in cannot be negative.'
        if self.quantity_out < 0:
            errors['quantity_out'] = 'Quantity out cannot be negative.'
        if self.quantity_in > 0 and self.quantity_out > 0:
            errors['quantity_in'] = 'An entry cannot have both quantity_in and quantity_out > 0.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.get_movement_type_display()} | "
            f"{getattr(self.item, 'name', 'N/A')} | "
            f"{getattr(self.warehouse, 'name', 'N/A')} | "
            f"In: {self.quantity_in} Out: {self.quantity_out}"
        )


class StockCostLayer(models.Model):
    """
    A FIFO cost layer: one row per inbound movement of a FIFO-valued item, holding
    the quantity received at a given unit cost and how much of it remains. Outbound
    movements consume layers oldest-first (`received_date`, then `created_at`), so the
    cost of goods issued reflects the actual purchase order. Weighted-average items do
    not create layers. The key mirrors the balance: (item, warehouse, bin, batch, status).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_cost_layers',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_cost_layers',
    )
    warehouse = models.ForeignKey(
        Warehouse, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_cost_layers',
    )
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_cost_layers',
    )
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_cost_layers',
    )
    stock_status = models.CharField(
        max_length=20, choices=StockStatus.choices, default=StockStatus.AVAILABLE,
    )

    received_date = models.DateField(null=False, blank=False)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    original_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    remaining_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    source_ledger_entry = models.ForeignKey(
        InventoryStockLedger, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='cost_layers',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Stock Cost Layer'
        verbose_name_plural = 'Stock Cost Layers'
        ordering = ['received_date', 'created_at']
        indexes = [
            models.Index(fields=['item', 'warehouse', 'bin', 'batch', 'stock_status']),
            models.Index(fields=['remaining_quantity']),
        ]

    def __str__(self):
        return f"Layer {self.item_id} @ {self.unit_cost} ({self.remaining_quantity} left)"


class StockLedgerSerial(models.Model):
    """
    Which specific serial numbers moved on a serial-tracked stock movement.
    One row per (ledger entry, serial) — serials are quantity-1, so the count of
    links on an entry equals its quantity. Inbound links register a serial into
    stock (status IN_STOCK); outbound links consume it (ISSUED / SCRAPPED).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ledger_entry = models.ForeignKey(
        InventoryStockLedger, null=False, blank=False,
        on_delete=models.CASCADE, related_name='serial_links',
    )
    serial_number = models.ForeignKey(
        'inventory_management.SerialNumber', null=False, blank=False,
        on_delete=models.PROTECT, related_name='ledger_links',
    )

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Stock Ledger Serial'
        verbose_name_plural = 'Stock Ledger Serials'
        indexes = [
            models.Index(fields=['ledger_entry']),
            models.Index(fields=['serial_number']),
        ]

    def __str__(self):
        return f"{self.serial_number_id} @ {self.ledger_entry_id}"


class WarehouseStockBalance(models.Model):
    """
    Running on-hand balance per (item, warehouse).
    Updated atomically on every approved stock movement.
    This is the source of truth for current stock levels.
    """

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='warehouse_stock_balances',
    )
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='warehouse_stock_balances',
    )
    warehouse = models.ForeignKey(
        Warehouse,
        null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='stock_balances',
    )
    # Optional bin/location within the warehouse. NULL = warehouse-level (un-binned)
    # default bucket; the unique constraint treats NULLs as equal (nulls_distinct=False)
    # so there is still exactly one default row per (item, warehouse, status).
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_balances',
    )
    # Optional batch/lot for batch-tracked items. Part of the key (nulls_distinct=False),
    # so non-batch stock keeps a single default row per (item, warehouse, bin, status).
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='stock_balances',
    )

    # Quality bucket — balances are tracked per status. Only AVAILABLE is consumable.
    stock_status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=StockStatus.choices,
        default=StockStatus.AVAILABLE,
    )

    # Current on-hand
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
    )
    # Soft-committed quantity (open reservations against this bucket). Available-to-promise
    # = quantity − reserved_quantity. Only the AVAILABLE bucket is ever reserved.
    reserved_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Quantity reserved by open demand; ATP = quantity − reserved_quantity.',
    )
    total_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Total inventory value in base currency (quantity × avg cost)',
    )
    average_unit_cost = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Weighted-average cost per unit (recalculated on every receipt)',
    )

    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Warehouse Stock Balance'
        verbose_name_plural = 'Warehouse Stock Balances'
        constraints = [
            # bin + batch are part of the key; nulls_distinct=False keeps the default
            # bucket unique per (item, warehouse, status) even when bin/batch are NULL.
            models.UniqueConstraint(
                fields=['item', 'warehouse', 'bin', 'batch', 'stock_status'],
                name='uniq_stock_balance_item_wh_bin_batch_status',
                nulls_distinct=False,
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'item']),
            models.Index(fields=['company', 'warehouse']),
            models.Index(fields=['item', 'warehouse', 'stock_status']),
            models.Index(fields=['item', 'warehouse', 'bin', 'batch', 'stock_status']),
        ]

    @property
    def available_to_promise(self):
        """On-hand minus open reservations — the quantity a new demand may claim."""
        return (self.quantity or _ZERO) - (self.reserved_quantity or _ZERO)

    def __str__(self):
        return (
            f"{getattr(self.item, 'name', 'N/A')} | "
            f"{getattr(self.warehouse, 'name', 'N/A')} | "
            f"Qty: {self.quantity} | Avg Cost: {self.average_unit_cost}"
        )


class StockReservation(models.Model):
    """
    A soft commitment of AVAILABLE stock to a demand document (any model — Material
    Issue now, Sales Order / production later — referenced generically by content type
    + object id, the same dispatch style as the signatory engine). While ACTIVE it adds
    to the bucket's `reserved_quantity` and reduces available-to-promise; it is CONSUMED
    when the demand withdraws the stock, or RELEASED if cancelled.
    """

    class ReservationStatus(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        CONSUMED = 'CONSUMED', 'Consumed'
        RELEASED = 'RELEASED', 'Released'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_reservations',
    )

    # Generic demand source (e.g. a MaterialIssue). Content-type dispatch, like signatory.
    source_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='stock_reservations',
    )
    source_object_id = models.CharField(max_length=64, null=True, blank=True)

    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_reservations',
    )
    warehouse = models.ForeignKey(
        Warehouse, null=False, blank=False,
        on_delete=models.PROTECT, related_name='stock_reservations',
    )
    bin = models.ForeignKey(
        'warehouse_management.BinLocation', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_reservations',
    )
    batch = models.ForeignKey(
        'inventory_management.Batch', null=True, blank=True,
        on_delete=models.PROTECT, related_name='stock_reservations',
    )

    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    status = models.CharField(
        max_length=20, choices=ReservationStatus.choices,
        default=ReservationStatus.ACTIVE,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='created_stock_reservations',
    )
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Stock Reservation'
        verbose_name_plural = 'Stock Reservations'
        indexes = [
            models.Index(fields=['item', 'warehouse', 'status']),
            models.Index(fields=['source_content_type', 'source_object_id']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"Reservation {self.item_id} x{self.quantity} ({self.status})"
