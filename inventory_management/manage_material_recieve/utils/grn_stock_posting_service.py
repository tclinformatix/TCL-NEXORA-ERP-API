"""
GRN Stock Posting Service
=========================
Handles all stock ledger and balance operations triggered by GRN approval/reversal.
Follows the same atomic-service pattern used in accounting/asset_management/utils/.

Responsibilities:
  - Create InventoryStockLedger entries (PURCHASE_RECEIPT or REVERSAL_RECEIPT)
  - Upsert WarehouseStockBalance using weighted-average costing (IAS 2)
  - Revert balances during GRN reversal using original ledger entry values
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger,
    WarehouseStockBalance,
    StockMovementType,
)

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class GRNStockPostingService:
    """
    Stateless service — instantiate per GRN operation.
    All public methods run inside the caller's @transaction.atomic block.
    """

    def post_receipt(self, grn, employee=None):
        """
        Create stock ledger entries and update warehouse balances for an approved GRN.
        Called once per GRN approval from GRNApprovalService.

        Returns a list of created InventoryStockLedger instances.
        """
        from snapshot.models import CompanyModelSnapShot

        purchaser = grn.purchase_order.purchaser
        company = CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first() if purchaser else None

        ledger_entries = []

        for line in grn.line_items.select_related(
            'po_line_item__item__sub_category__category',
        ).all():
            accepted_qty = line.accepted_quantity or _ZERO
            if accepted_qty <= _ZERO:
                continue

            unit_cost = self._compute_landed_unit_cost(line, grn)
            total_cost = (accepted_qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

            item = line.po_line_item.item
            warehouse = grn.warehouse

            balance = self._get_or_create_balance(item, warehouse, company)
            new_qty = balance.quantity + accepted_qty
            new_value = balance.total_value + total_cost
            new_avg = (new_value / new_qty).quantize(_SIX, rounding=ROUND_HALF_UP) if new_qty > _ZERO else unit_cost

            ledger = InventoryStockLedger(
                company=company,
                movement_type=StockMovementType.PURCHASE_RECEIPT,
                item=item,
                warehouse=warehouse,
                date=grn.receive_date,
                quantity_in=accepted_qty,
                quantity_out=_ZERO,
                unit_cost=unit_cost,
                total_cost=total_cost,
                running_quantity=new_qty,
                running_value=new_value,
                grn=grn,
                grn_line=line,
                is_reversal=False,
                created_by=employee,
            )
            ledger.save()
            ledger_entries.append(ledger)

            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty,
                total_value=new_value,
                average_unit_cost=new_avg,
            )

        return ledger_entries

    def post_reversal(self, grn, employee=None):
        """
        Reverse stock entries for a previously approved GRN.
        Creates REVERSAL_RECEIPT ledger entries and decrements warehouse balances.
        Called from GRNApprovalService.reverse().

        Returns a list of created reversal InventoryStockLedger instances.
        """
        original_entries = InventoryStockLedger.objects.filter(
            grn=grn, is_reversal=False,
        ).select_related('item', 'warehouse', 'grn_line')

        if not original_entries.exists():
            raise ValidationError(
                f'No stock ledger entries found for GRN {grn.grn_no}. Cannot reverse.'
            )

        reversal_entries = []

        for original in original_entries:
            item = original.item
            warehouse = original.warehouse

            try:
                balance = WarehouseStockBalance.objects.select_for_update().get(
                    item=item, warehouse=warehouse,
                )
            except WarehouseStockBalance.DoesNotExist:
                raise ValidationError(
                    f'No stock balance found for item {item.name} in warehouse '
                    f'{warehouse.name}. Cannot reverse GRN {grn.grn_no}.'
                )

            if balance.quantity < original.quantity_in:
                raise ValidationError(
                    f'Insufficient stock for item "{item.name}" in warehouse '
                    f'"{warehouse.name}". Available: {balance.quantity}, '
                    f'Required for reversal: {original.quantity_in}.'
                )

            new_qty = balance.quantity - original.quantity_in
            cost_to_deduct = (original.quantity_in * original.unit_cost).quantize(
                _THREE, rounding=ROUND_HALF_UP
            )
            new_value = max(_ZERO, balance.total_value - cost_to_deduct)
            new_avg = (
                (new_value / new_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
                if new_qty > _ZERO else _ZERO
            )

            reversal = InventoryStockLedger(
                company=original.company,
                movement_type=StockMovementType.REVERSAL_RECEIPT,
                item=item,
                warehouse=warehouse,
                date=grn.receive_date,
                quantity_in=_ZERO,
                quantity_out=original.quantity_in,
                unit_cost=original.unit_cost,
                total_cost=cost_to_deduct,
                running_quantity=new_qty,
                running_value=new_value,
                grn=grn,
                grn_line=original.grn_line,
                is_reversal=True,
                reversal_of=original,
                created_by=employee,
            )
            reversal.save()
            reversal_entries.append(reversal)

            WarehouseStockBalance.objects.filter(pk=balance.pk).update(
                quantity=new_qty,
                total_value=new_value,
                average_unit_cost=new_avg,
            )

        return reversal_entries

    def link_journal_to_ledger_entries(self, grn, journal_entry):
        """
        After journal creation, link the JournalEntry FK to all ledger entries for this GRN.
        """
        InventoryStockLedger.objects.filter(grn=grn, is_reversal=False).update(
            journal_entry=journal_entry
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _compute_landed_unit_cost(self, grn_line, grn):
        """
        IAS 2 landed cost: PO unit price (base currency) + proportional transport/handling.

        Proportion = line_gross_value / total_grn_gross_value × total_landed_costs
        """
        po_line = grn_line.po_line_item
        accepted_qty = grn_line.accepted_quantity or _ZERO
        po_unit_price = po_line.unit_price or _ZERO

        gross_line_value = (accepted_qty * po_unit_price).quantize(_THREE, rounding=ROUND_HALF_UP)

        # Compute total GRN gross value (sum of accepted_qty × unit_price across all lines)
        total_grn_gross = _ZERO
        for line in grn.line_items.all():
            total_grn_gross += (
                (line.accepted_quantity or _ZERO) * (line.po_line_item.unit_price or _ZERO)
            )

        # Proportional landed cost allocation (in transport_cost_currency)
        total_landed_local = (grn.total_transport_cost or _ZERO) + (grn.total_load_unload_cost or _ZERO)
        if total_grn_gross > _ZERO and total_landed_local > _ZERO:
            proportion = gross_line_value / total_grn_gross
            line_landed_local = (proportion * total_landed_local).quantize(_THREE, rounding=ROUND_HALF_UP)
            # Convert to base currency using GRN's exchange rate
            rate = grn.transport_cost_exchange_rate or Decimal('1')
            line_landed_base = (line_landed_local * rate).quantize(_THREE, rounding=ROUND_HALF_UP)
        else:
            line_landed_base = _ZERO

        # PO is already in purchase_currency; convert to base currency via PO exchange rate
        po_exchange_rate = getattr(grn.purchase_order, 'exchange_rate', Decimal('1')) or Decimal('1')
        po_unit_price_base = (po_unit_price * po_exchange_rate).quantize(_SIX, rounding=ROUND_HALF_UP)

        landed_per_unit = (
            (line_landed_base / accepted_qty).quantize(_SIX, rounding=ROUND_HALF_UP)
            if accepted_qty > _ZERO else _ZERO
        )

        return po_unit_price_base + landed_per_unit

    def _get_or_create_balance(self, item, warehouse, company=None):
        """
        Fetch or create a WarehouseStockBalance with select_for_update for concurrency safety.
        """
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item,
            warehouse=warehouse,
            defaults={
                'company': company,
                'quantity': _ZERO,
                'total_value': _ZERO,
                'average_unit_cost': _ZERO,
            },
        )
        return balance
