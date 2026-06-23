"""
Stock Adjustment Stock Service
==============================
Writes stock on (IN) or off (OUT) the AVAILABLE bucket per adjustment line.
  IN  → add quantity at the entered unit cost (weighted-average recompute)
  OUT → withdraw quantity at the current weighted-average cost

  post_adjustment(adjustment, employee)  → returns (in_total, out_total) base value
  post_reversal(adjustment, employee)    → mirror each line
  link_journal_to_ledger_entries

All public methods run inside the caller's @transaction.atomic block. Only AVAILABLE
is touched; OUT never drives a balance negative.
"""

from decimal import Decimal

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.stock_management.utils.batch_service import resolve_out_batch
from inventory_management.stock_adjustment.models import AdjustmentDirection

_ZERO = Decimal('0')


class StockAdjustmentStockService:

    def __init__(self):
        self._movement = StockMovementService()

    def post_adjustment(self, adjustment, employee=None):
        in_total = _ZERO
        out_total = _ZERO
        for line in adjustment.line_items.select_related('item').order_by('line_no'):
            if line.direction == AdjustmentDirection.IN:
                in_total += self._write_on(adjustment, line, employee, is_reversal=False)
            else:
                out_total += self._write_off(adjustment, line, employee, is_reversal=False)
        return in_total, out_total

    def post_reversal(self, adjustment, employee=None):
        for line in adjustment.line_items.select_related('item').order_by('line_no'):
            # Reverse the original effect: an IN is taken back out, an OUT is put back in.
            if line.direction == AdjustmentDirection.IN:
                self._write_off(adjustment, line, employee, is_reversal=True)
            else:
                self._write_on(adjustment, line, employee, is_reversal=True)

    def link_journal_to_ledger_entries(self, adjustment, journal_entry):
        InventoryStockLedger.objects.filter(stock_adjustment=adjustment).update(
            journal_entry=journal_entry,
        )

    # ── Internals ──────────────────────────────────────────────────────────────

    def _write_on(self, adjustment, line, employee, *, is_reversal):
        qty = line.quantity or _ZERO
        if qty <= _ZERO:
            return _ZERO

        _ledger, move_value = self._movement.apply_in(
            company=adjustment.company, item=line.item, warehouse=adjustment.warehouse,
            stock_status=StockStatus.AVAILABLE, bin=getattr(line, 'bin', None),
            batch=getattr(line, 'batch', None),
            movement_type=StockMovementType.ADJUSTMENT_IN,
            date=adjustment.adjustment_date, quantity=qty, unit_cost=line.unit_cost or _ZERO,
            source_links={'stock_adjustment': adjustment, 'stock_adjustment_line': line},
            is_reversal=is_reversal, employee=employee,
        )
        if not is_reversal:
            line.total_cost = move_value
            line.last_updated_by = employee
            line.save(update_fields=['total_cost', 'last_updated_by', 'last_updated_at'])
        return move_value

    def _write_off(self, adjustment, line, employee, *, is_reversal):
        qty = line.quantity or _ZERO
        if qty <= _ZERO:
            return _ZERO

        # Original write-off uses current WAVG (unit_cost=None); reversal of a write-on
        # uses the line's recorded cost. Batch: explicit/FEFO on the original write-off,
        # the line's own batch when reversing a write-on.
        bin = getattr(line, 'bin', None)
        out_unit_cost = (line.unit_cost or None) if is_reversal else None
        batch = line.batch if is_reversal else resolve_out_batch(
            line.item, adjustment.warehouse, qty, bin=bin, batch_id=line.batch_id)
        _ledger, unit_cost, move_value = self._movement.apply_out(
            company=adjustment.company, item=line.item, warehouse=adjustment.warehouse,
            stock_status=StockStatus.AVAILABLE, bin=bin, batch=batch,
            movement_type=StockMovementType.ADJUSTMENT_OUT,
            date=adjustment.adjustment_date, quantity=qty, unit_cost=out_unit_cost,
            source_links={'stock_adjustment': adjustment, 'stock_adjustment_line': line},
            is_reversal=is_reversal, employee=employee,
        )
        if not is_reversal:
            line.unit_cost = unit_cost
            line.total_cost = move_value
            line.batch = batch
            line.last_updated_by = employee
            line.save(update_fields=['unit_cost', 'total_cost', 'batch',
                                     'last_updated_by', 'last_updated_at'])
        return move_value
