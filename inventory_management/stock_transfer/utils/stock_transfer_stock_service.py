"""
Stock Transfer Stock Service
============================
Moves AVAILABLE stock from a source warehouse to a destination warehouse, value
preserved at the source weighted-average cost. Two append-only ledger rows per line
(OUT of source, IN to destination) keep the immutable-ledger invariant intact.

  post_transfer(transfer, employee)   → INTERNAL_TRANSFER_OUT + INTERNAL_TRANSFER_IN
  post_reversal(transfer, employee)   → mirror legs (back to source)

Only the AVAILABLE bucket is touched. Total company inventory value is unchanged,
so there is no GL posting in the base case.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger,
    WarehouseStockBalance,
    StockMovementType,
    StockStatus,
)

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class StockTransferStockService:
    """Stateless service — instantiate per transfer operation."""

    def post_transfer(self, transfer, employee=None):
        """Withdraw each line from source AVAILABLE and receive into destination AVAILABLE."""
        total_value = _ZERO
        for line in transfer.line_items.select_related('item').order_by('line_no'):
            value = self._move(
                transfer, line, employee,
                source=transfer.source_warehouse,
                destination=transfer.destination_warehouse,
                out_type=StockMovementType.INTERNAL_TRANSFER_OUT,
                in_type=StockMovementType.INTERNAL_TRANSFER_IN,
                is_reversal=False,
                set_line_cost=True,
            )
            total_value += value
        return total_value

    def post_reversal(self, transfer, employee=None):
        """Reverse the transfer: withdraw from destination, return to source."""
        for line in transfer.line_items.select_related('item').order_by('line_no'):
            self._move(
                transfer, line, employee,
                source=transfer.destination_warehouse,
                destination=transfer.source_warehouse,
                out_type=StockMovementType.INTERNAL_TRANSFER_OUT,
                in_type=StockMovementType.INTERNAL_TRANSFER_IN,
                is_reversal=True,
                set_line_cost=False,
            )

    # ── Internals ──────────────────────────────────────────────────────────────

    def _move(self, transfer, line, employee, *, source, destination,
              out_type, in_type, is_reversal, set_line_cost):
        qty = line.quantity or _ZERO
        if qty <= _ZERO:
            return _ZERO

        item = line.item
        company = transfer.company

        # ── Withdraw from source AVAILABLE ──
        src_balance = self._locked_available_balance(item, source, qty)
        unit_cost = src_balance.average_unit_cost or _ZERO
        # On reversal the value to move back is what was originally taken (line.unit_cost).
        if is_reversal:
            unit_cost = line.unit_cost or unit_cost
        move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        new_src_qty = src_balance.quantity - qty
        new_src_value = max(_ZERO, src_balance.total_value - move_value)
        self._write_ledger(
            company=company, transfer=transfer, line=line, movement_type=out_type,
            item=item, warehouse=source, date=transfer.transfer_date,
            quantity_in=_ZERO, quantity_out=qty, unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_src_qty, running_value=new_src_value,
            is_reversal=is_reversal, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=src_balance.pk).update(
            quantity=new_src_qty, total_value=new_src_value,
        )

        # ── Receive into destination AVAILABLE (weighted-average) ──
        dst_balance = self._get_or_create_balance(item, destination, company)
        new_dst_qty = dst_balance.quantity + qty
        new_dst_value = dst_balance.total_value + move_value
        new_dst_avg = (
            (new_dst_value / new_dst_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
            if new_dst_qty > _ZERO else unit_cost
        )
        self._write_ledger(
            company=company, transfer=transfer, line=line, movement_type=in_type,
            item=item, warehouse=destination, date=transfer.transfer_date,
            quantity_in=qty, quantity_out=_ZERO, unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_dst_qty, running_value=new_dst_value,
            is_reversal=is_reversal, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=dst_balance.pk).update(
            quantity=new_dst_qty, total_value=new_dst_value, average_unit_cost=new_dst_avg,
        )

        if set_line_cost:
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
                f'Insufficient available stock for item "{getattr(item, "name", item.pk)}" '
                f'in warehouse "{getattr(warehouse, "name", warehouse.pk)}". '
                f'Available: {balance.quantity}, Required: {qty}.'
            )
        return balance

    def _get_or_create_balance(self, item, warehouse, company):
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item, warehouse=warehouse, stock_status=StockStatus.AVAILABLE,
            defaults={
                'company': company, 'quantity': _ZERO,
                'total_value': _ZERO, 'average_unit_cost': _ZERO,
            },
        )
        return balance

    def _write_ledger(self, *, company, transfer, line, movement_type, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, is_reversal, employee):
        InventoryStockLedger(
            company=company,
            movement_type=movement_type,
            stock_status=StockStatus.AVAILABLE,
            item=item,
            warehouse=warehouse,
            date=date,
            quantity_in=quantity_in,
            quantity_out=quantity_out,
            unit_cost=unit_cost,
            total_cost=total_cost,
            running_quantity=running_quantity,
            running_value=running_value,
            stock_transfer=transfer,
            stock_transfer_line=line,
            is_reversal=is_reversal,
            created_by=employee,
        ).save()
