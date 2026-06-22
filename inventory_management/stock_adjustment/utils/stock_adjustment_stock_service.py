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

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockMovementType, StockStatus,
)
from inventory_management.stock_adjustment.models import AdjustmentDirection

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class StockAdjustmentStockService:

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
        item = line.item
        warehouse = adjustment.warehouse
        company = adjustment.company
        unit_cost = line.unit_cost or _ZERO
        move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        balance = self._get_or_create_balance(item, warehouse, company)
        new_qty = balance.quantity + qty
        new_value = balance.total_value + move_value
        new_avg = ((new_value / new_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
                   if new_qty > _ZERO else unit_cost)
        self._write_ledger(
            company=company, adjustment=adjustment, line=line,
            movement_type=StockMovementType.ADJUSTMENT_IN, item=item, warehouse=warehouse,
            date=adjustment.adjustment_date, quantity_in=qty, quantity_out=_ZERO,
            unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_qty, running_value=new_value,
            is_reversal=is_reversal, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=balance.pk).update(
            quantity=new_qty, total_value=new_value, average_unit_cost=new_avg,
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
        item = line.item
        warehouse = adjustment.warehouse
        company = adjustment.company

        balance = self._locked_available_balance(item, warehouse, qty)
        # On the original write-off use current WAVG; on reversal of a write-on use the line cost.
        unit_cost = (line.unit_cost or balance.average_unit_cost) if is_reversal else (balance.average_unit_cost or _ZERO)
        move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        new_qty = balance.quantity - qty
        new_value = max(_ZERO, balance.total_value - move_value)
        self._write_ledger(
            company=company, adjustment=adjustment, line=line,
            movement_type=StockMovementType.ADJUSTMENT_OUT, item=item, warehouse=warehouse,
            date=adjustment.adjustment_date, quantity_in=_ZERO, quantity_out=qty,
            unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_qty, running_value=new_value,
            is_reversal=is_reversal, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=balance.pk).update(
            quantity=new_qty, total_value=new_value,
        )
        if not is_reversal:
            line.unit_cost = unit_cost
            line.total_cost = move_value
            line.last_updated_by = employee
            line.save(update_fields=['unit_cost', 'total_cost', 'last_updated_by', 'last_updated_at'])
        return move_value

    def _locked_available_balance(self, item, warehouse, qty):
        try:
            balance = WarehouseStockBalance.objects.select_for_update().get(
                item=item, warehouse=warehouse, stock_status=StockStatus.AVAILABLE,
            )
        except WarehouseStockBalance.DoesNotExist:
            raise ValidationError(
                f'No available stock for item "{getattr(item, "name", item.pk)}" '
                f'in warehouse "{getattr(warehouse, "name", warehouse.pk)}".'
            )
        if balance.quantity < qty:
            raise ValidationError(
                f'Insufficient available stock to write off item '
                f'"{getattr(item, "name", item.pk)}". Available: {balance.quantity}, Required: {qty}.'
            )
        return balance

    def _get_or_create_balance(self, item, warehouse, company):
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item, warehouse=warehouse, stock_status=StockStatus.AVAILABLE,
            defaults={'company': company, 'quantity': _ZERO,
                      'total_value': _ZERO, 'average_unit_cost': _ZERO},
        )
        return balance

    def _write_ledger(self, *, company, adjustment, line, movement_type, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, is_reversal, employee):
        InventoryStockLedger(
            company=company, movement_type=movement_type, stock_status=StockStatus.AVAILABLE,
            item=item, warehouse=warehouse, date=date,
            quantity_in=quantity_in, quantity_out=quantity_out,
            unit_cost=unit_cost, total_cost=total_cost,
            running_quantity=running_quantity, running_value=running_value,
            stock_adjustment=adjustment, stock_adjustment_line=line,
            is_reversal=is_reversal, created_by=employee,
        ).save()
