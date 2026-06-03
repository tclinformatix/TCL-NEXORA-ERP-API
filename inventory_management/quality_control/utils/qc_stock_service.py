"""
QC Stock Disposition Service
============================
Moves quarantined stock per QC inspection outcome. Mirrors the atomic,
weighted-average pattern of GRNStockPostingService.

  release_to_available(qc_line, qty)  → QUARANTINE → AVAILABLE (status reclass)
  withdraw_for_return(qc_line, qty)   → QUARANTINE → out (staged for vendor return)
  withdraw_for_scrap(qc_line, qty)    → QUARANTINE → out (scrap / write-off)

All public methods run inside the caller's @transaction.atomic block and each
returns the base-currency value moved (so the accounting layer can post the
matching GL entry for returns / scrap).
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


class QCStockDispositionService:
    """Stateless service — instantiate per QC operation."""

    def release_to_available(self, qc_line, qty, employee=None):
        """
        Reclassify `qty` of an item from QUARANTINE to AVAILABLE at the
        quarantine bucket's weighted-average cost. Two append-only ledger rows
        keep the immutable-ledger invariant intact; total valuation is unchanged.

        Returns the base-currency value moved.
        """
        if qty <= _ZERO:
            return _ZERO

        item, warehouse, company, grn, grn_line = self._line_context(qc_line)
        quarantine = self._locked_quarantine_balance(item, warehouse, qty)
        unit_cost = quarantine.average_unit_cost or _ZERO
        move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        # ── Decrement QUARANTINE bucket (avg cost unchanged) ──
        new_q_qty = quarantine.quantity - qty
        new_q_value = max(_ZERO, quarantine.total_value - move_value)
        self._write_ledger(
            company=company, movement_type=StockMovementType.QC_RELEASE_OUT,
            stock_status=StockStatus.QUARANTINE, item=item, warehouse=warehouse,
            date=grn.receive_date, quantity_in=_ZERO, quantity_out=qty,
            unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_q_qty, running_value=new_q_value,
            grn=grn, grn_line=grn_line, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=quarantine.pk).update(
            quantity=new_q_qty, total_value=new_q_value,
        )

        # ── Increment AVAILABLE bucket (weighted-average) ──
        available = self._get_or_create_balance(item, warehouse, company, StockStatus.AVAILABLE)
        new_a_qty = available.quantity + qty
        new_a_value = available.total_value + move_value
        new_a_avg = (
            (new_a_value / new_a_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
            if new_a_qty > _ZERO else unit_cost
        )
        self._write_ledger(
            company=company, movement_type=StockMovementType.QC_RELEASE_IN,
            stock_status=StockStatus.AVAILABLE, item=item, warehouse=warehouse,
            date=grn.receive_date, quantity_in=qty, quantity_out=_ZERO,
            unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_a_qty, running_value=new_a_value,
            grn=grn, grn_line=grn_line, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=available.pk).update(
            quantity=new_a_qty, total_value=new_a_value, average_unit_cost=new_a_avg,
        )

        return move_value

    def withdraw_for_return(self, qc_line, qty, employee=None):
        """Withdraw `qty` from QUARANTINE for vendor return. Returns value withdrawn."""
        return self._withdraw(qc_line, qty, StockMovementType.QC_REJECT_OUT, employee)

    def withdraw_for_scrap(self, qc_line, qty, employee=None):
        """Withdraw `qty` from QUARANTINE for scrap / write-off. Returns value withdrawn."""
        return self._withdraw(qc_line, qty, StockMovementType.QC_SCRAP_OUT, employee)

    def adjust_available_value(self, qc_line, amount, employee=None):
        """
        Reduce the AVAILABLE balance VALUE (not quantity) by `amount` for a
        conditional price adjustment, keeping the stock subledger in step with
        the GL credit to inventory. Writes a value-only ADJUSTMENT_OUT row.

        Returns the value adjusted.
        """
        if amount <= _ZERO:
            return _ZERO

        item, warehouse, company, grn, grn_line = self._line_context(qc_line)
        available = self._get_or_create_balance(item, warehouse, company, StockStatus.AVAILABLE)

        amount = min(amount, available.total_value or _ZERO)
        if amount <= _ZERO:
            return _ZERO

        new_value = max(_ZERO, available.total_value - amount)
        new_avg = (
            (new_value / available.quantity).quantize(_SIX, rounding=ROUND_HALF_UP)
            if available.quantity > _ZERO else _ZERO
        )
        self._write_ledger(
            company=company, movement_type=StockMovementType.ADJUSTMENT_OUT,
            stock_status=StockStatus.AVAILABLE, item=item, warehouse=warehouse,
            date=grn.receive_date, quantity_in=_ZERO, quantity_out=_ZERO,
            unit_cost=_ZERO, total_cost=amount,
            running_quantity=available.quantity, running_value=new_value,
            grn=grn, grn_line=grn_line, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=available.pk).update(
            total_value=new_value, average_unit_cost=new_avg,
        )
        return amount

    # ── Internals ──────────────────────────────────────────────────────────────

    def _withdraw(self, qc_line, qty, movement_type, employee):
        if qty <= _ZERO:
            return _ZERO

        item, warehouse, company, grn, grn_line = self._line_context(qc_line)
        quarantine = self._locked_quarantine_balance(item, warehouse, qty)
        unit_cost = quarantine.average_unit_cost or _ZERO
        move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

        new_q_qty = quarantine.quantity - qty
        new_q_value = max(_ZERO, quarantine.total_value - move_value)
        self._write_ledger(
            company=company, movement_type=movement_type,
            stock_status=StockStatus.QUARANTINE, item=item, warehouse=warehouse,
            date=grn.receive_date, quantity_in=_ZERO, quantity_out=qty,
            unit_cost=unit_cost, total_cost=move_value,
            running_quantity=new_q_qty, running_value=new_q_value,
            grn=grn, grn_line=grn_line, employee=employee,
        )
        WarehouseStockBalance.objects.filter(pk=quarantine.pk).update(
            quantity=new_q_qty, total_value=new_q_value,
        )
        return move_value

    def _line_context(self, qc_line):
        from snapshot.models import CompanyModelSnapShot

        grn_line = qc_line.grn_line
        grn = grn_line.grn
        item = qc_line.item
        warehouse = grn.warehouse
        purchaser = grn.purchase_order.purchaser
        company = CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first() if purchaser else None
        return item, warehouse, company, grn, grn_line

    def _locked_quarantine_balance(self, item, warehouse, qty):
        try:
            balance = WarehouseStockBalance.objects.select_for_update().get(
                item=item, warehouse=warehouse, stock_status=StockStatus.QUARANTINE,
            )
        except WarehouseStockBalance.DoesNotExist:
            raise ValidationError(
                f'No quarantine stock found for item "{getattr(item, "name", item.pk)}" '
                f'in warehouse "{getattr(warehouse, "name", warehouse.pk)}".'
            )
        if balance.quantity < qty:
            raise ValidationError(
                f'Insufficient quarantine stock for item "{getattr(item, "name", item.pk)}" '
                f'in warehouse "{getattr(warehouse, "name", warehouse.pk)}". '
                f'Available: {balance.quantity}, Required: {qty}.'
            )
        return balance

    def _get_or_create_balance(self, item, warehouse, company, stock_status):
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item, warehouse=warehouse, stock_status=stock_status,
            defaults={
                'company': company,
                'quantity': _ZERO,
                'total_value': _ZERO,
                'average_unit_cost': _ZERO,
            },
        )
        return balance

    def _write_ledger(self, *, company, movement_type, stock_status, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, grn, grn_line, employee):
        ledger = InventoryStockLedger(
            company=company,
            movement_type=movement_type,
            stock_status=stock_status,
            item=item,
            warehouse=warehouse,
            date=date,
            quantity_in=quantity_in,
            quantity_out=quantity_out,
            unit_cost=unit_cost,
            total_cost=total_cost,
            running_quantity=running_quantity,
            running_value=running_value,
            grn=grn,
            grn_line=grn_line,
            is_reversal=False,
            created_by=employee,
        )
        ledger.save()
        return ledger
