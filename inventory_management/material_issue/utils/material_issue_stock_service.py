"""
Material Issue Stock Service
============================
Withdraws AVAILABLE stock on material-issue approval and restores it on reversal.
Delegates the per-line ledger-write + balance-upsert to the shared
`StockMovementService` (the single place stock is mutated); this service only
maps issue lines onto those primitives and snapshots the resolved cost.

  post_issue(issue, employee)     → MATERIAL_ISSUE_OUT from AVAILABLE (per line)
  post_reversal(issue, employee)  → MATERIAL_ISSUE_REVERSAL back into AVAILABLE
  link_journal_to_ledger_entries  → stamp the GL JournalEntry onto the issue's rows

All public methods run inside the caller's @transaction.atomic block. Only the
AVAILABLE bucket is ever touched (the only consumable stock).
"""

from decimal import Decimal

from inventory_management.stock_management.models import (
    InventoryStockLedger,
    StockMovementType,
    StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.stock_management.utils.batch_service import resolve_out_batch
from inventory_management.stock_management.utils import serial_service
from inventory_management.material_issue.utils import material_issue_source_service

_ZERO = Decimal('0')


class MaterialIssueStockService:
    """Stateless service — instantiate per material-issue operation."""

    def __init__(self):
        self._movement = StockMovementService()

    def post_issue(self, issue, employee=None):
        """
        Withdraw every line's quantity from the warehouse AVAILABLE bucket at the
        current weighted-average cost. Sets line.unit_cost / line.total_cost and
        writes one MATERIAL_ISSUE_OUT ledger row per line.

        Also stamps each line's receipt provenance (which GRN line supplied the stock)
        from the cost layers the withdrawal actually consumed.

        Returns the total base-currency value consumed.
        """
        company = issue.company
        warehouse = issue.warehouse
        total_value = _ZERO
        per_line_layers = {}

        for line in issue.line_items.select_related('item').order_by('line_no'):
            qty = line.quantity or _ZERO
            if qty <= _ZERO:
                continue

            bin = getattr(line, 'bin', None)
            batch = resolve_out_batch(line.item, warehouse, qty, bin=bin, batch_id=line.batch_id)

            ledger, unit_cost, move_value = self._movement.apply_out(
                company=company, item=line.item, warehouse=warehouse,
                movement_type=StockMovementType.MATERIAL_ISSUE_OUT,
                stock_status=StockStatus.AVAILABLE, bin=bin, batch=batch,
                date=issue.issue_date, quantity=qty,
                source_links={'material_issue': issue, 'material_issue_line': line},
                employee=employee,
            )
            serial_service.consume_serials_out(
                ledger, line.item, getattr(line, 'serial_numbers', None))

            line.unit_cost = unit_cost
            line.total_cost = move_value
            line.batch = batch
            line.last_updated_by = employee
            line.save(update_fields=['unit_cost', 'total_cost', 'batch',
                                     'last_updated_by', 'last_updated_at'])

            # Which receipts these units came from (FIFO only; empty otherwise).
            per_line_layers[line.pk] = getattr(ledger, 'consumed_cost_layers', []) or []

            total_value += move_value

        # Stamp provenance after costing, so line.unit_cost is settled first.
        material_issue_source_service.stamp_sources(issue, per_line_layers)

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

            ledger, _tc = self._movement.apply_in(
                company=company, item=line.item, warehouse=warehouse,
                movement_type=StockMovementType.MATERIAL_ISSUE_REVERSAL,
                stock_status=StockStatus.AVAILABLE,
                bin=getattr(line, 'bin', None), batch=line.batch,
                date=issue.issue_date, quantity=qty,
                unit_cost=line.unit_cost or _ZERO,
                source_links={'material_issue': issue, 'material_issue_line': line},
                is_reversal=True, employee=employee,
            )
            # Reversal returns the issued units to stock — serials go back IN_STOCK.
            serial_service.register_serials_in(
                ledger, line.item, getattr(line, 'serial_numbers', None), company=company)

    def link_journal_to_ledger_entries(self, issue, journal_entry):
        InventoryStockLedger.objects.filter(material_issue=issue).update(
            journal_entry=journal_entry,
        )
