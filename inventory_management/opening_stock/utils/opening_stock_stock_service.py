"""
Opening Stock Stock Service
===========================
Loads initial quantities + values into AVAILABLE on approval and removes them on
reversal. Idempotency guard prevents opening the same item/warehouse twice.

  post_opening(opening, employee)   → OPENING_STOCK rows into AVAILABLE
  post_reversal(opening, employee)  → withdraw the opened quantity
  link_journal_to_ledger_entries
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockMovementType, StockStatus,
)

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class OpeningStockStockService:

    def post_opening(self, opening, employee=None):
        self._guard_not_already_opened(opening)
        company = opening.company
        warehouse = opening.warehouse
        total_value = _ZERO

        for line in opening.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue
            unit_cost = line.unit_cost or _ZERO
            move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

            balance = self._get_or_create_balance(line.item, warehouse, company)
            new_qty = balance.quantity + qty
            new_value = balance.total_value + move_value
            new_avg = ((new_value / new_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
                       if new_qty > _ZERO else unit_cost)
            self._write_ledger(
                company=company, opening=opening, line=line,
                movement_type=StockMovementType.OPENING_STOCK, item=line.item, warehouse=warehouse,
                date=opening.opening_date, quantity_in=qty, quantity_out=_ZERO,
                unit_cost=unit_cost, total_cost=move_value,
                running_quantity=new_qty, running_value=new_value,
                is_reversal=False, employee=employee,
            )
            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty, total_value=new_value, average_unit_cost=new_avg,
            )
            line.total_cost = move_value
            line.last_updated_by = employee
            line.save(update_fields=['total_cost', 'last_updated_by', 'last_updated_at'])
            total_value += move_value

        return total_value

    def post_reversal(self, opening, employee=None):
        warehouse = opening.warehouse
        for line in opening.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue
            unit_cost = line.unit_cost or _ZERO
            move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
            try:
                balance = WarehouseStockBalance.objects.select_for_update().get(
                    item=line.item, warehouse=warehouse, stock_status=StockStatus.AVAILABLE)
            except WarehouseStockBalance.DoesNotExist:
                raise ValidationError(
                    f'Cannot reverse opening stock for "{getattr(line.item, "name", line.item.pk)}": '
                    f'no available balance.')
            if balance.quantity < qty:
                raise ValidationError(
                    f'Cannot reverse opening stock for "{getattr(line.item, "name", line.item.pk)}": '
                    f'available {balance.quantity} < opened {qty}.')
            new_qty = balance.quantity - qty
            new_value = max(_ZERO, balance.total_value - move_value)
            self._write_ledger(
                company=opening.company, opening=opening, line=line,
                movement_type=StockMovementType.OPENING_STOCK, item=line.item, warehouse=warehouse,
                date=opening.opening_date, quantity_in=_ZERO, quantity_out=qty,
                unit_cost=unit_cost, total_cost=move_value,
                running_quantity=new_qty, running_value=new_value,
                is_reversal=True, employee=employee,
            )
            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty, total_value=new_value,
            )

    def link_journal_to_ledger_entries(self, opening, journal_entry):
        InventoryStockLedger.objects.filter(opening_stock=opening).update(journal_entry=journal_entry)

    # ── Internals ──────────────────────────────────────────────────────────────

    def _guard_not_already_opened(self, opening):
        item_ids = list(opening.line_items.values_list('item_id', flat=True))
        already = InventoryStockLedger.objects.filter(
            warehouse=opening.warehouse,
            movement_type=StockMovementType.OPENING_STOCK,
            is_reversal=False,
            item_id__in=item_ids,
        ).exclude(opening_stock=opening).values_list('item_id', flat=True).distinct()
        already = set(already)
        if already:
            names = list(opening.line_items.filter(item_id__in=already)
                         .values_list('item__name', flat=True))
            raise ValidationError(
                'Opening stock has already been loaded for these items in this warehouse: '
                + ', '.join(str(n) for n in names))

    def _get_or_create_balance(self, item, warehouse, company):
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item, warehouse=warehouse, stock_status=StockStatus.AVAILABLE,
            defaults={'company': company, 'quantity': _ZERO,
                      'total_value': _ZERO, 'average_unit_cost': _ZERO},
        )
        return balance

    def _write_ledger(self, *, company, opening, line, movement_type, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, is_reversal, employee):
        InventoryStockLedger(
            company=company, movement_type=movement_type, stock_status=StockStatus.AVAILABLE,
            item=item, warehouse=warehouse, date=date,
            quantity_in=quantity_in, quantity_out=quantity_out,
            unit_cost=unit_cost, total_cost=total_cost,
            running_quantity=running_quantity, running_value=running_value,
            opening_stock=opening, opening_stock_line=line,
            is_reversal=is_reversal, created_by=employee,
        ).save()
