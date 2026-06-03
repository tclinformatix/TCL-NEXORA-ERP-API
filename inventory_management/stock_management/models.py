import uuid
from django.db import models
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from inventory_management.warehouse_management.models import Warehouse

_ZERO = 0


class StockMovementType(models.TextChoices):
    PURCHASE_RECEIPT = 'PURCHASE_RECEIPT', 'Purchase Receipt'
    REVERSAL_RECEIPT = 'REVERSAL_RECEIPT', 'Reversal of Purchase Receipt'
    SALES_ISSUE = 'SALES_ISSUE', 'Sales Issue'
    SALES_RETURN = 'SALES_RETURN', 'Sales Return'
    INTERNAL_TRANSFER_IN = 'INTERNAL_TRANSFER_IN', 'Internal Transfer In'
    INTERNAL_TRANSFER_OUT = 'INTERNAL_TRANSFER_OUT', 'Internal Transfer Out'
    ADJUSTMENT_IN = 'ADJUSTMENT_IN', 'Adjustment In'
    ADJUSTMENT_OUT = 'ADJUSTMENT_OUT', 'Adjustment Out'
    OPENING_STOCK = 'OPENING_STOCK', 'Opening Stock'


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
        max_digits=18, decimal_places=6, default=0,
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

    # Current on-hand
    quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
    )
    total_value = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text='Total inventory value in base currency (quantity × avg cost)',
    )
    average_unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, default=0,
        help_text='Weighted-average cost per unit (recalculated on every receipt)',
    )

    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'stock_management'
        verbose_name = 'Warehouse Stock Balance'
        verbose_name_plural = 'Warehouse Stock Balances'
        unique_together = [['item', 'warehouse']]
        indexes = [
            models.Index(fields=['company', 'item']),
            models.Index(fields=['company', 'warehouse']),
        ]

    def __str__(self):
        return (
            f"{getattr(self.item, 'name', 'N/A')} | "
            f"{getattr(self.warehouse, 'name', 'N/A')} | "
            f"Qty: {self.quantity} | Avg Cost: {self.average_unit_cost}"
        )
