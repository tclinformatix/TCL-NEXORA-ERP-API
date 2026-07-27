"""
Shared stock-movement primitives
=================================
The single place that mutates stock: every movement service (GRN receipt, QC
disposition, Material Issue, Stock Transfer, Stock Adjustment, Opening Stock)
delegates its per-line ledger-write + balance-upsert here instead of repeating
it. Two primitives compose every movement:

    apply_in(...)   → a quantity ENTERS a (item, warehouse, status) bucket.
                      Weighted-average upsert of WarehouseStockBalance + an IN
                      InventoryStockLedger row.
    apply_out(...)  → a quantity LEAVES a bucket at its current cost.
                      Locked withdrawal (never negative) + an OUT ledger row.

Higher-level moves compose them: a transfer is apply_out(source)+apply_in(dest);
a QC release is apply_out(QUARANTINE)+apply_in(AVAILABLE) at the same unit cost.

This is the extension point for the advanced-stock phases:
  - bin / batch dimensions widen the balance key (see `_balance_lookup`);
  - reservation reads/writes `reserved_quantity` on the same locked row;
  - FIFO overrides the OUT unit cost via a costing strategy.
Each lands in THIS module so the six services inherit it unchanged.

All methods run inside the caller's `@transaction.atomic` block.
"""

import logging
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger,
    WarehouseStockBalance,
    StockStatus,
)
from inventory_management.stock_management.utils import costing_service

logger = logging.getLogger(__name__)

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class StockMovementService:
    """Stateless — instantiate per operation (or reuse; it holds no state)."""

    # ── balance resolution ─────────────────────────────────────────────────
    # Later phases widen the key here (bin, batch); today it is
    # (item, warehouse, stock_status). Keeping it in one method means the six
    # services never learn the new dimensions directly.

    def _balance_lookup(self, *, item, warehouse, stock_status, bin=None, batch=None):
        return {
            'item': item, 'warehouse': warehouse, 'bin': bin,
            'batch': batch, 'stock_status': stock_status,
        }

    def _get_or_create_balance(self, *, company, item, warehouse, stock_status, bin=None, batch=None):
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            **self._balance_lookup(item=item, warehouse=warehouse, stock_status=stock_status,
                                   bin=bin, batch=batch),
            defaults={
                'company': company,
                'quantity': _ZERO,
                'total_value': _ZERO,
                'average_unit_cost': _ZERO,
            },
        )
        return balance

    def _locked_balance(self, *, item, warehouse, stock_status, bin=None, batch=None):
        try:
            return WarehouseStockBalance.objects.select_for_update().get(
                **self._balance_lookup(item=item, warehouse=warehouse, stock_status=stock_status,
                                       bin=bin, batch=batch)
            )
        except WarehouseStockBalance.DoesNotExist:
            return None

    # ── primitives ─────────────────────────────────────────────────────────

    def apply_in(self, *, company, item, warehouse, movement_type, date, quantity,
                 unit_cost, stock_status=StockStatus.AVAILABLE, bin=None, batch=None,
                 source_links=None, is_reversal=False, reversal_of=None, employee=None):
        """
        Book `quantity` INTO a bucket at `unit_cost`, weighted-average upsert.
        Returns (ledger_row, total_cost).
        """
        qty = Decimal(str(quantity or _ZERO))
        unit_cost = Decimal(str(unit_cost or _ZERO))
        total_cost = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        balance = self._get_or_create_balance(
            company=company, item=item, warehouse=warehouse, stock_status=stock_status,
            bin=bin, batch=batch,
        )
        new_qty = balance.quantity + qty
        new_value = balance.total_value + total_cost
        new_avg = (
            (new_value / new_qty).quantize(_THREE, rounding=ROUND_HALF_UP)
            if new_qty > _ZERO else unit_cost
        )

        ledger = self._write_ledger(
            company=company, movement_type=movement_type, stock_status=stock_status,
            item=item, warehouse=warehouse, bin=bin, batch=batch, date=date,
            quantity_in=qty, quantity_out=_ZERO,
            unit_cost=unit_cost, total_cost=total_cost,
            running_quantity=new_qty, running_value=new_value,
            source_links=source_links, is_reversal=is_reversal,
            reversal_of=reversal_of, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=balance.pk).update(
            quantity=new_qty, total_value=new_value, average_unit_cost=new_avg,
        )
        # FIFO items: open a cost layer for this receipt (no-op for weighted-average).
        costing_service.create_layer(
            company=company, item=item, warehouse=warehouse, stock_status=stock_status,
            unit_cost=unit_cost, quantity=qty, received_date=date, bin=bin, batch=batch,
            ledger_entry=ledger,
        )
        return ledger, total_cost

    def apply_out(self, *, company, item, warehouse, movement_type, date, quantity,
                  stock_status=StockStatus.AVAILABLE, bin=None, batch=None, unit_cost=None,
                  source_links=None, is_reversal=False, reversal_of=None, recompute_avg=False,
                  employee=None):
        """
        Withdraw `quantity` FROM a bucket. When `unit_cost` is None the bucket's
        current weighted-average cost is used (FIFO will override this later).
        Guards against withdrawing more than on hand. Returns (ledger_row, unit_cost, total_cost).

        The returned ledger row also carries `consumed_cost_layers` — [(layer, qty_taken), ...]
        for a FIFO withdrawal, empty otherwise. It is a transient attribute (not a DB field)
        describing which receipts the units came from.

        `recompute_avg`: by default a proportional withdrawal leaves the bucket's
        weighted-average cost untouched (the consumption case). When the withdrawal
        is at an externally-supplied cost that need not equal the bucket average
        (e.g. unwinding a specific receipt at its own landed cost), pass True to
        re-derive the average from the remaining value/quantity.
        """
        qty = Decimal(str(quantity or _ZERO))
        consumed_layers = []

        balance = self._locked_balance(item=item, warehouse=warehouse, stock_status=stock_status,
                                       bin=bin, batch=batch)
        if balance is None:
            where = f'warehouse "{getattr(warehouse, "name", warehouse.pk)}"'
            if bin is not None:
                where += f', bin "{getattr(bin, "code", bin.pk)}"'
            if batch is not None:
                where += f', batch "{getattr(batch, "batch_number", batch.pk)}"'
            raise ValidationError(
                f'No {stock_status} stock for item "{getattr(item, "name", item.pk)}" in {where}.'
            )
        if balance.quantity < qty:
            raise ValidationError(
                f'Insufficient {stock_status} stock for item "{getattr(item, "name", item.pk)}" '
                f'in warehouse "{getattr(warehouse, "name", warehouse.pk)}". '
                f'Available: {balance.quantity}, Required: {qty}.'
            )

        if unit_cost is not None:
            # Cost supplied by the caller (reversals, value-preserving second legs).
            resolved_unit_cost = Decimal(str(unit_cost))
            total_cost = (qty * resolved_unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
        else:
            # Cost determined by the bucket's strategy: FIFO consumes oldest layers,
            # otherwise the running weighted-average prices the withdrawal.
            fifo = None
            if not is_reversal and costing_service.is_fifo(item):
                fifo = costing_service.consume_fifo_layers(
                    item=item, warehouse=warehouse, stock_status=stock_status,
                    quantity=qty, bin=bin, batch=batch)
            if fifo is not None:
                resolved_unit_cost, total_cost, consumed_layers = fifo
                recompute_avg = True  # FIFO cost is not the proportional average
            else:
                resolved_unit_cost = balance.average_unit_cost or _ZERO
                total_cost = (qty * resolved_unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
        new_qty = balance.quantity - qty
        # The clamp keeps a bucket's carried value from going negative, but when
        # `total_cost` exceeds what the bucket carries the excess is dropped: the ledger
        # row still records the full `total_cost` while the balance only sheds what it
        # had. That is real, permanent subledger drift, so it is recorded rather than
        # silently swallowed — the GL reconciliation's LEDGER_VS_BALANCE bucket reports
        # it and routes it to a Stock Adjustment. Deliberately not "repaired" here:
        # inventing value to make two numbers agree is the same sin as a GL plug.
        if total_cost > balance.total_value:
            logger.warning(
                'Inventory value clamp: withdrawal cost %s exceeds carried value %s for '
                'item=%s warehouse=%s status=%s bin=%s batch=%s movement=%s — %s of value '
                'dropped from the balance but retained on the ledger row.',
                total_cost, balance.total_value, getattr(item, 'pk', item),
                getattr(warehouse, 'pk', warehouse), stock_status,
                getattr(bin, 'pk', None), getattr(batch, 'pk', None), movement_type,
                total_cost - balance.total_value,
            )
        new_value = max(_ZERO, balance.total_value - total_cost)

        ledger = self._write_ledger(
            company=company, movement_type=movement_type, stock_status=stock_status,
            item=item, warehouse=warehouse, bin=bin, batch=batch, date=date,
            quantity_in=_ZERO, quantity_out=qty,
            unit_cost=resolved_unit_cost, total_cost=total_cost,
            running_quantity=new_qty, running_value=new_value,
            source_links=source_links, is_reversal=is_reversal,
            reversal_of=reversal_of, employee=employee,
        )
        balance_update = {'quantity': new_qty, 'total_value': new_value}
        if recompute_avg:
            balance_update['average_unit_cost'] = (
                (new_value / new_qty).quantize(_THREE, rounding=ROUND_HALF_UP)
                if new_qty > _ZERO else _ZERO
            )
        WarehouseStockBalance.objects.filter(pk=balance.pk).update(**balance_update)
        # Provenance of this withdrawal, for callers that trace consumption back to the
        # receipt it came from (Material Issue → GRN line). Carried on the ledger row
        # rather than widening the return tuple, so the other five movement services keep
        # unpacking (ledger, unit_cost, total_cost) unchanged. Empty for weighted-average
        # items, which have no layers and therefore no traceable origin.
        ledger.consumed_cost_layers = consumed_layers
        return ledger, resolved_unit_cost, total_cost

    # ── ledger write ───────────────────────────────────────────────────────

    def _write_ledger(self, *, company, movement_type, stock_status, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, source_links, is_reversal,
                      reversal_of, employee, bin=None, batch=None):
        ledger = InventoryStockLedger(
            company=company,
            movement_type=movement_type,
            stock_status=stock_status,
            item=item,
            warehouse=warehouse,
            bin=bin,
            batch=batch,
            date=date,
            quantity_in=quantity_in,
            quantity_out=quantity_out,
            unit_cost=unit_cost,
            total_cost=total_cost,
            running_quantity=running_quantity,
            running_value=running_value,
            is_reversal=is_reversal,
            reversal_of=reversal_of,
            created_by=employee,
            **(source_links or {}),
        )
        ledger.save()
        return ledger
