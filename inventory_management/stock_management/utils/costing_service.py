"""
Costing strategy — weighted-average vs FIFO
==========================================
The effective valuation method of an item is its `valuation_method_override`, else
its category's `valuation_method`. Weighted-average is the default and unchanged
(the bucket's running average prices every issue). FIFO items keep **cost layers**:
each inbound movement creates a `StockCostLayer`, and each outbound consumes layers
oldest-first so cost-of-goods reflects the actual purchase order.

Used only by `StockMovementService`:
  - `is_fifo(item)`             — pick the strategy.
  - `create_layer(...)`         — on every FIFO inbound (apply_in).
  - `consume_fifo_layers(...)`  — on every FIFO outbound (apply_out); returns the
                                  blended (unit_cost, total_cost, consumed), or None when
                                  there aren't enough layers (legacy stock → caller falls
                                  back to weighted-average for that withdrawal). `consumed`
                                  is the per-layer split [(layer, qty_taken), ...], which
                                  lets callers trace an issue back to the receipt that
                                  brought the stock in (each layer carries the source
                                  ledger entry, hence the GRN line).

All functions run inside the caller's @transaction.atomic block.
"""

from decimal import Decimal, ROUND_HALF_UP

from inventory_management.models import ValuationMethods
from inventory_management.stock_management.models import StockCostLayer

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


def effective_method(item):
    override = getattr(item, 'valuation_method_override', None)
    if override:
        return override
    category = getattr(getattr(item, 'sub_category', None), 'category', None)
    return getattr(category, 'valuation_method', ValuationMethods.WEIGHTED_AVG)


def is_fifo(item):
    return effective_method(item) == ValuationMethods.FIFO


def create_layer(*, company, item, warehouse, stock_status, unit_cost, quantity,
                 received_date, bin=None, batch=None, ledger_entry=None):
    """Open a FIFO cost layer for an inbound movement (no-op for non-FIFO items)."""
    qty = Decimal(str(quantity or _ZERO))
    if qty <= _ZERO or not is_fifo(item):
        return None
    return StockCostLayer.objects.create(
        company=company, item=item, warehouse=warehouse, bin=bin, batch=batch,
        stock_status=stock_status, received_date=received_date,
        unit_cost=Decimal(str(unit_cost or _ZERO)),
        original_quantity=qty, remaining_quantity=qty, source_ledger_entry=ledger_entry,
    )


def consume_fifo_layers(*, item, warehouse, stock_status, quantity, bin=None, batch=None):
    """
    Consume `quantity` from the oldest layers first. Returns
    (unit_cost, total_cost, consumed) where unit_cost is the quantity-weighted blend
    and `consumed` is [(layer, qty_taken), ...] in consumption order, or None when the
    layers don't cover the quantity (caller then uses the bucket's weighted-average).

    `consumed` is the provenance of the withdrawal: each layer's `source_ledger_entry`
    identifies the inbound movement (and so the GRN line) the units came from.
    """
    qty = Decimal(str(quantity or _ZERO))
    if qty <= _ZERO:
        return None
    layers = list(
        StockCostLayer.objects.select_for_update().filter(
            item=item, warehouse=warehouse, bin=bin, batch=batch,
            stock_status=stock_status, remaining_quantity__gt=_ZERO,
        ).order_by('received_date', 'created_at')
    )
    available = sum((l.remaining_quantity for l in layers), _ZERO)
    if available < qty:
        return None  # legacy / insufficient layers → fall back to weighted-average

    remaining = qty
    total_cost = _ZERO
    consumed = []
    for layer in layers:
        if remaining <= _ZERO:
            break
        take = min(layer.remaining_quantity, remaining)
        total_cost += (take * layer.unit_cost)
        StockCostLayer.objects.filter(pk=layer.pk).update(
            remaining_quantity=layer.remaining_quantity - take)
        consumed.append((layer, take))
        remaining -= take

    total_cost = total_cost.quantize(_THREE, rounding=ROUND_HALF_UP)
    unit_cost = (total_cost / qty).quantize(_THREE, rounding=ROUND_HALF_UP) if qty > _ZERO else _ZERO
    return unit_cost, total_cost, consumed
