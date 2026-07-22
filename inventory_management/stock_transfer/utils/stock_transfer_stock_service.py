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

from decimal import Decimal

from inventory_management.stock_management.models import (
    StockMovementType,
    StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.stock_management.utils.batch_service import resolve_out_batch

_ZERO = Decimal('0')


class StockTransferStockService:
    """Stateless service — instantiate per transfer operation."""

    def __init__(self):
        self._movement = StockMovementService()

    def post_transfer(self, transfer, employee=None):
        """Withdraw each line from source AVAILABLE and receive into destination AVAILABLE."""
        total_value = _ZERO
        per_line_layers = {}
        for line in transfer.line_items.select_related('item').order_by('line_no'):
            value, consumed_layers = self._move(
                transfer, line, employee,
                source=transfer.source_warehouse,
                destination=transfer.destination_warehouse,
                source_bin=getattr(line, 'source_bin', None),
                destination_bin=getattr(line, 'destination_bin', None),
                is_reversal=False, set_line_cost=True,
            )
            total_value += value
            # Which receipts these units came from (FIFO only; empty otherwise).
            per_line_layers[line.pk] = consumed_layers

        # Stamp receipt provenance after costing, so line.unit_cost is settled first.
        from inventory_management.stock_transfer.utils import stock_transfer_source_service
        stock_transfer_source_service.stamp_sources(transfer, per_line_layers)
        return total_value

    def post_reversal(self, transfer, employee=None):
        """Reverse the transfer: withdraw from destination, return to source (bins swap too)."""
        for line in transfer.line_items.select_related('item').order_by('line_no'):
            self._move(
                transfer, line, employee,
                source=transfer.destination_warehouse,
                destination=transfer.source_warehouse,
                source_bin=getattr(line, 'destination_bin', None),
                destination_bin=getattr(line, 'source_bin', None),
                is_reversal=True, set_line_cost=False,
            )

    # ── Internals ──────────────────────────────────────────────────────────────

    def _move(self, transfer, line, employee, *, source, destination,
              source_bin, destination_bin, is_reversal, set_line_cost):
        qty = line.quantity or _ZERO
        if qty <= _ZERO:
            return _ZERO, []

        item = line.item
        company = transfer.company
        links = {'stock_transfer': transfer, 'stock_transfer_line': line}

        # Batch (batch-tracked items): explicit/FEFO from the source on the forward move,
        # the line's recorded batch on reversal. The same batch is received at destination.
        if is_reversal:
            batch = line.batch
        else:
            batch = resolve_out_batch(item, source, qty, bin=source_bin, batch_id=line.batch_id)

        # Withdraw from source AVAILABLE at its current average (or, on reversal, at the
        # cost originally moved), then receive that same value into destination AVAILABLE.
        out_unit_cost = (line.unit_cost or None) if is_reversal else None
        _out, unit_cost, move_value = self._movement.apply_out(
            company=company, item=item, warehouse=source, stock_status=StockStatus.AVAILABLE,
            bin=source_bin, batch=batch, movement_type=StockMovementType.INTERNAL_TRANSFER_OUT,
            date=transfer.transfer_date, quantity=qty, unit_cost=out_unit_cost,
            source_links=links, is_reversal=is_reversal, employee=employee,
        )
        self._movement.apply_in(
            company=company, item=item, warehouse=destination, stock_status=StockStatus.AVAILABLE,
            bin=destination_bin, batch=batch, movement_type=StockMovementType.INTERNAL_TRANSFER_IN,
            date=transfer.transfer_date, quantity=qty, unit_cost=unit_cost,
            source_links=links, is_reversal=is_reversal, employee=employee,
        )

        if set_line_cost:
            line.unit_cost = unit_cost
            line.total_cost = move_value
            line.batch = batch
            line.last_updated_by = employee
            line.save(update_fields=['unit_cost', 'total_cost', 'batch',
                                     'last_updated_by', 'last_updated_at'])

        # The cost layers this withdrawal consumed (FIFO items only) — the provenance of
        # what moved. Empty for weighted-average / legacy stock.
        consumed_layers = (getattr(_out, 'consumed_cost_layers', []) or []) if not is_reversal else []
        return move_value, consumed_layers
