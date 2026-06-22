"""
Opening Stock Stock Service
===========================
Loads initial quantities + values into AVAILABLE on approval and removes them on
reversal. Idempotency guard prevents opening the same item/warehouse twice.

  post_opening(opening, employee)   → OPENING_STOCK rows into AVAILABLE
  post_reversal(opening, employee)  → withdraw the opened quantity
  link_journal_to_ledger_entries
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.stock_management.utils import serial_service
from inventory_management.models import SerialNumber

_ZERO = Decimal('0')


class OpeningStockStockService:

    def __init__(self):
        self._movement = StockMovementService()

    def post_opening(self, opening, employee=None):
        self._guard_not_already_opened(opening)
        company = opening.company
        warehouse = opening.warehouse
        total_value = _ZERO

        for line in opening.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue

            ledger, move_value = self._movement.apply_in(
                company=company, item=line.item, warehouse=warehouse,
                stock_status=StockStatus.AVAILABLE, bin=getattr(line, 'bin', None),
                batch=getattr(line, 'batch', None),
                movement_type=StockMovementType.OPENING_STOCK,
                date=opening.opening_date, quantity=qty, unit_cost=line.unit_cost or _ZERO,
                source_links={'opening_stock': opening, 'opening_stock_line': line},
                employee=employee,
            )
            serial_service.register_serials_in(
                ledger, line.item, getattr(line, 'serial_numbers', None), company=company)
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
            ledger, _uc, _tc = self._movement.apply_out(
                company=opening.company, item=line.item, warehouse=warehouse,
                stock_status=StockStatus.AVAILABLE, bin=getattr(line, 'bin', None),
                batch=getattr(line, 'batch', None),
                movement_type=StockMovementType.OPENING_STOCK,
                date=opening.opening_date, quantity=qty, unit_cost=line.unit_cost or _ZERO,
                source_links={'opening_stock': opening, 'opening_stock_line': line},
                is_reversal=True, employee=employee,
            )
            # Undo the registration — the serials leave stock again.
            serial_service.consume_serials_out(
                ledger, line.item, getattr(line, 'serial_numbers', None),
                new_status=SerialNumber.SerialStatus.SCRAPPED)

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
