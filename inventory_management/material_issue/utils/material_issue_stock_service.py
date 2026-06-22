"""
Material Issue Stock Service
============================
Withdraws AVAILABLE stock on material-issue approval and restores it on reversal.
Mirrors the atomic, weighted-average pattern of GRNStockPostingService /
QCStockDispositionService.

  post_issue(issue, employee)     → MATERIAL_ISSUE_OUT from AVAILABLE (per line)
  post_reversal(issue, employee)  → MATERIAL_ISSUE_REVERSAL back into AVAILABLE
  link_journal_to_ledger_entries  → stamp the GL JournalEntry onto the issue's rows

All public methods run inside the caller's @transaction.atomic block. Only the
AVAILABLE bucket is ever touched (the only consumable stock).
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


class MaterialIssueStockService:
    """Stateless service — instantiate per material-issue operation."""

    def post_issue(self, issue, employee=None):
        """
        Withdraw every line's quantity from the warehouse AVAILABLE bucket at the
        current weighted-average cost. Sets line.unit_cost / line.total_cost and
        writes one MATERIAL_ISSUE_OUT ledger row per line.

        Returns the total base-currency value consumed.
        """
        company = issue.company
        warehouse = issue.warehouse
        total_value = _ZERO

        for line in issue.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue

            balance = self._locked_available_balance(line.item, warehouse, qty)
            unit_cost = balance.average_unit_cost or _ZERO
            move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

            new_qty = balance.quantity - qty
            new_value = max(_ZERO, balance.total_value - move_value)
            # Weighted-average cost is unchanged by an issue (proportional withdrawal).
            self._write_ledger(
                company=company, issue=issue, line=line,
                movement_type=StockMovementType.MATERIAL_ISSUE_OUT,
                item=line.item, warehouse=warehouse, date=issue.issue_date,
                quantity_in=_ZERO, quantity_out=qty,
                unit_cost=unit_cost, total_cost=move_value,
                running_quantity=new_qty, running_value=new_value,
                is_reversal=False, employee=employee,
            )
            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty, total_value=new_value,
            )

            line.unit_cost = unit_cost
            line.total_cost = move_value
            line.last_updated_by = employee
            line.save(update_fields=['unit_cost', 'total_cost', 'last_updated_by', 'last_updated_at'])

            total_value += move_value

        return total_value

    def post_reversal(self, issue, employee=None):
        """
        Restore every line's quantity back into AVAILABLE at the cost originally
        consumed (line.unit_cost), recomputing the weighted-average. Writes a
        MATERIAL_ISSUE_REVERSAL ledger row per line.
        """
        company = issue.company
        warehouse = issue.warehouse

        for line in issue.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue

            unit_cost = line.unit_cost or _ZERO
            move_value = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

            balance = self._get_or_create_balance(line.item, warehouse, company)
            new_qty = balance.quantity + qty
            new_value = balance.total_value + move_value
            new_avg = (
                (new_value / new_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
                if new_qty > _ZERO else unit_cost
            )
            self._write_ledger(
                company=company, issue=issue, line=line,
                movement_type=StockMovementType.MATERIAL_ISSUE_REVERSAL,
                item=line.item, warehouse=warehouse, date=issue.issue_date,
                quantity_in=qty, quantity_out=_ZERO,
                unit_cost=unit_cost, total_cost=move_value,
                running_quantity=new_qty, running_value=new_value,
                is_reversal=True, employee=employee,
            )
            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty, total_value=new_value, average_unit_cost=new_avg,
            )

    def link_journal_to_ledger_entries(self, issue, journal_entry):
        InventoryStockLedger.objects.filter(material_issue=issue).update(
            journal_entry=journal_entry,
        )

    # ── Internals ──────────────────────────────────────────────────────────────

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
                'company': company,
                'quantity': _ZERO,
                'total_value': _ZERO,
                'average_unit_cost': _ZERO,
            },
        )
        return balance

    def _write_ledger(self, *, company, issue, line, movement_type, item, warehouse,
                      date, quantity_in, quantity_out, unit_cost, total_cost,
                      running_quantity, running_value, is_reversal, employee):
        ledger = InventoryStockLedger(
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
            material_issue=issue,
            material_issue_line=line,
            is_reversal=is_reversal,
            created_by=employee,
        )
        ledger.save()
        return ledger
