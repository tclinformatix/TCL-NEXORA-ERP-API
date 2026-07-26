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
    StockStatus,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)

_SIX = Decimal('0.000001')
_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class GRNStockPostingService:
    """
    Stateless service — instantiate per GRN operation.
    All public methods run inside the caller's @transaction.atomic block.
    Per-line ledger-write + balance-upsert is delegated to StockMovementService.
    """

    def __init__(self):
        self._movement = StockMovementService()

    def post_receipt(self, grn, employee=None):
        """
        Create stock ledger entries and update warehouse balances for an approved GRN.
        Called once per GRN approval from GRNApprovalService.

        Receive-to-quarantine: the FULL received quantity is booked into the
        QUARANTINE stock bucket. QC inspection later reclassifies it to AVAILABLE
        (accept) or withdraws it (reject → return/scrap).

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
            received_qty = line.received_quantity or _ZERO
            if received_qty <= _ZERO:
                continue

            unit_cost = self._compute_landed_unit_cost(line, grn)
            item = line.po_line_item.item

            ledger, _total = self._movement.apply_in(
                company=company, item=item, warehouse=grn.warehouse,
                movement_type=StockMovementType.QC_RECEIPT_QUARANTINE,
                stock_status=StockStatus.QUARANTINE, bin=getattr(line, 'bin', None),
                batch=getattr(line, 'batch', None),
                date=grn.receive_date, quantity=received_qty, unit_cost=unit_cost,
                source_links={'grn': grn, 'grn_line': line}, employee=employee,
            )
            ledger_entries.append(ledger)

        return ledger_entries

    def post_requisition_receipt(self, grn, employee=None):
        """
        Book a REQUISITION_GENERAL receipt straight into AVAILABLE stock (no QC / quarantine).
        Valued at the per-line received_unit_cost. Returns the created ledger rows.
        """
        company = self._requisition_company(grn)

        ledger_entries = []
        for line in grn.line_items.select_related(
            'item__sub_category__category', 'requisition_line',
        ).all():
            received_qty = line.received_quantity or _ZERO
            if received_qty <= _ZERO:
                continue

            unit_cost = line.received_unit_cost or _ZERO
            ledger, _total = self._movement.apply_in(
                company=company, item=line.item, warehouse=grn.warehouse,
                movement_type=StockMovementType.REQUISITION_RECEIPT,
                stock_status=StockStatus.AVAILABLE, bin=getattr(line, 'bin', None),
                batch=getattr(line, 'batch', None),
                date=grn.receive_date, quantity=received_qty, unit_cost=unit_cost,
                source_links={'grn': grn, 'grn_line': line}, employee=employee,
            )
            ledger_entries.append(ledger)

        return ledger_entries

    def post_requisition_receipt_reversal(self, grn, employee=None):
        """
        Reverse a REQUISITION_GENERAL receipt: withdraw the received quantity back out of
        AVAILABLE at its original unit cost. apply_out hard-guards against negative stock, so
        if the received goods were already consumed the reversal fails cleanly.
        """
        original_entries = InventoryStockLedger.objects.filter(
            grn=grn, is_reversal=False,
            movement_type=StockMovementType.REQUISITION_RECEIPT,
        ).select_related('item', 'warehouse', 'grn_line')

        if not original_entries.exists():
            raise ValidationError(
                f'No stock ledger entries found for receipt {grn.grn_no}. Cannot reverse.'
            )

        reversal_entries = []
        for original in original_entries:
            reversal, _uc, _tc = self._movement.apply_out(
                company=original.company, item=original.item, warehouse=original.warehouse,
                movement_type=StockMovementType.REVERSAL_REQUISITION_RECEIPT,
                stock_status=StockStatus.AVAILABLE, bin=original.bin, batch=original.batch,
                date=grn.receive_date, quantity=original.quantity_in,
                unit_cost=original.unit_cost, recompute_avg=True,
                is_reversal=True, reversal_of=original,
                source_links={'grn': grn, 'grn_line': original.grn_line}, employee=employee,
            )
            reversal_entries.append(reversal)

        return reversal_entries

    def _requisition_company(self, grn):
        """Company snapshot for a requisition-general receipt (from the project chain)."""
        try:
            return grn.requisition.project.project_type.company
        except AttributeError:
            return None

    def post_reversal(self, grn, employee=None):
        """
        Reverse stock entries for a previously approved GRN.
        Creates REVERSAL_RECEIPT ledger entries and decrements warehouse balances.
        Called from GRNApprovalService.reverse().

        Returns a list of created reversal InventoryStockLedger instances.
        """
        # Guard: once QC has dispositioned any quarantined goods (release / reject /
        # scrap), the receipt can no longer be cleanly unwound — block reversal.
        qc_disposition_types = (
            StockMovementType.QC_RELEASE_OUT,
            StockMovementType.QC_RELEASE_IN,
            StockMovementType.QC_REJECT_OUT,
            StockMovementType.QC_SCRAP_OUT,
        )
        if InventoryStockLedger.objects.filter(
            grn=grn, movement_type__in=qc_disposition_types,
        ).exists():
            raise ValidationError(
                f'GRN {grn.grn_no} cannot be reversed because its received goods have '
                f'already been QC-dispositioned. Reverse the QC inspection first.'
            )

        original_entries = InventoryStockLedger.objects.filter(
            grn=grn, is_reversal=False,
            movement_type=StockMovementType.QC_RECEIPT_QUARANTINE,
        ).select_related('item', 'warehouse', 'grn_line')

        if not original_entries.exists():
            raise ValidationError(
                f'No stock ledger entries found for GRN {grn.grn_no}. Cannot reverse.'
            )

        reversal_entries = []

        for original in original_entries:
            # Unwind the receipt at the original landed cost (not the current average),
            # re-deriving the bucket average so value removed == value added.
            reversal, _uc, _tc = self._movement.apply_out(
                company=original.company, item=original.item, warehouse=original.warehouse,
                movement_type=StockMovementType.REVERSAL_RECEIPT,
                stock_status=StockStatus.QUARANTINE, bin=original.bin, batch=original.batch,
                date=grn.receive_date, quantity=original.quantity_in,
                unit_cost=original.unit_cost, recompute_avg=True,
                is_reversal=True, reversal_of=original,
                source_links={'grn': grn, 'grn_line': original.grn_line}, employee=employee,
            )
            reversal_entries.append(reversal)

        return reversal_entries

    def link_journal_to_ledger_entries(self, grn, journal_entry):
        """
        After journal creation, link the JournalEntry FK to all ledger entries for this GRN.
        """
        InventoryStockLedger.objects.filter(grn=grn, is_reversal=False).update(
            journal_entry=journal_entry
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def compute_line_landed_base(self, grn_line, grn):
        """
        Transport + handling cost capitalised onto this GRN line, in base currency,
        per the GRN's landed_cost_allocation_method. This is the single source of truth
        reused by both the inventory unit cost and the GR-IR/landed-cost journal split.

          EXPLICIT     — line bears exactly its own transport_cost + load_unload_cost
                         (items with none bear none — truly dynamic).
          BY_VALUE     — header total split by line goods value (received × unit_price).
          BY_QUANTITY  — header total split by received quantity.
        """
        from inventory_management.manage_material_recieve.models import LandedCostAllocationMethod

        method = grn.landed_cost_allocation_method or LandedCostAllocationMethod.EXPLICIT
        rate = grn.transport_cost_exchange_rate or Decimal('1')
        received_qty = grn_line.received_quantity or _ZERO
        if received_qty <= _ZERO:
            return _ZERO

        if method == LandedCostAllocationMethod.EXPLICIT:
            line_landed_local = (grn_line.transport_cost or _ZERO) + (grn_line.load_unload_cost or _ZERO)
            return (line_landed_local * rate).quantize(_THREE, rounding=ROUND_HALF_UP)

        total_landed_local = (grn.total_transport_cost or _ZERO) + (grn.total_load_unload_cost or _ZERO)
        if total_landed_local <= _ZERO:
            return _ZERO

        if method == LandedCostAllocationMethod.BY_QUANTITY:
            line_basis = received_qty
            total_basis = sum((l.received_quantity or _ZERO) for l in grn.line_items.all())
        else:  # BY_VALUE
            line_basis = received_qty * (grn_line.po_line_item.unit_price or _ZERO)
            total_basis = sum(
                (l.received_quantity or _ZERO) * (l.po_line_item.unit_price or _ZERO)
                for l in grn.line_items.all()
            )

        if total_basis <= _ZERO:
            return _ZERO
        proportion = Decimal(line_basis) / Decimal(total_basis)
        line_landed_local = (proportion * total_landed_local).quantize(_THREE, rounding=ROUND_HALF_UP)
        return (line_landed_local * rate).quantize(_THREE, rounding=ROUND_HALF_UP)

    def _compute_landed_unit_cost(self, grn_line, grn):
        """IAS 2 landed unit cost: PO unit price (base) + allocated transport/handling per unit."""
        po_line = grn_line.po_line_item
        received_qty = grn_line.received_quantity or _ZERO
        po_unit_price = po_line.unit_price or _ZERO

        po_exchange_rate = getattr(grn.purchase_order, 'exchange_rate', Decimal('1')) or Decimal('1')
        po_unit_price_base = (po_unit_price * po_exchange_rate).quantize(_THREE, rounding=ROUND_HALF_UP)

        line_landed_base = self.compute_line_landed_base(grn_line, grn)
        landed_per_unit = (
            (line_landed_base / received_qty).quantize(_THREE, rounding=ROUND_HALF_UP)
            if received_qty > _ZERO else _ZERO
        )
        return po_unit_price_base + landed_per_unit

    def _get_or_create_balance(self, item, warehouse, company=None, stock_status=StockStatus.AVAILABLE):
        """
        Fetch or create a WarehouseStockBalance for a given quality bucket,
        with select_for_update for concurrency safety.
        """
        balance, _ = WarehouseStockBalance.objects.select_for_update().get_or_create(
            item=item,
            warehouse=warehouse,
            stock_status=stock_status,
            defaults={
                'company': company,
                'quantity': _ZERO,
                'total_value': _ZERO,
                'average_unit_cost': _ZERO,
            },
        )
        return balance
