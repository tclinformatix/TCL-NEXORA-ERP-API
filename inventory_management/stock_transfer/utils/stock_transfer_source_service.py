"""
Stock Transfer — receipt provenance
===================================
Answers "which GRN (and therefore which PO) supplied the stock this transfer moved?"

A transfer withdraws from the source warehouse bucket, not from a document, so the link
back to the receipt has to be established from what the costing engine actually consumed:

  FIFO_LAYER — the withdrawal consumed specific `StockCostLayer` rows, each of which
               carries the inbound ledger entry that opened it, which carries the GRN
               line. Exact, and exactly matches the cost that was posted.
  BATCH      — non-FIFO but batch-tracked: the consumed batch was received by a specific
               GRN line (`GoodsReceiptNoteLineItem.batch`).
  UNTRACEABLE— weighted-average, non-batch stock is physically commingled. Once two
               receipts are averaged into one bucket there is no fact of the matter about
               which one a withdrawal came from, so we record none. Never guess.

Written once at approval; a reversal deliberately leaves the stamps in place as the record
of what was moved. A direct copy of `material_issue_source_service`, minus the header-PO
rollup (a stock transfer has no purchase-order header).

All public functions run inside the caller's @transaction.atomic block.
"""

import logging
from decimal import Decimal

from inventory_management.stock_transfer.models import (
    StockTransferLineSource,
    SourceLinkBasis,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


def _grn_line_from_layer(layer, ledger_map=None):
    """The GRN line behind a FIFO cost layer, via the inbound ledger entry that opened it."""
    ledger_id = getattr(layer, 'source_ledger_entry_id', None)
    if ledger_id is None:
        return None
    if ledger_map is not None:
        return ledger_map.get(ledger_id)
    ledger = layer.source_ledger_entry
    return getattr(ledger, 'grn_line', None) if ledger else None


def _build_ledger_map(per_line_layers):
    """Resolve every consumed layer's originating GRN line in ONE query."""
    ledger_ids = {
        layer.source_ledger_entry_id
        for layers in per_line_layers.values()
        for layer, _qty in (layers or [])
        if getattr(layer, 'source_ledger_entry_id', None)
    }
    if not ledger_ids:
        return {}

    from inventory_management.stock_management.models import InventoryStockLedger
    rows = (
        InventoryStockLedger.objects
        .filter(pk__in=ledger_ids, grn_line__isnull=False)
        .select_related('grn_line__po_line_item')
    )
    return {row.pk: row.grn_line for row in rows}


def _grn_line_from_batch(batch):
    """
    The GRN line that received a batch. Guard against a batch number reused across
    receipts — with no way to tell which the withdrawn units belonged to, that is
    untraceable, not a coin flip.
    """
    if batch is None:
        return None
    from inventory_management.manage_material_recieve.models import (
        GoodsReceiptNoteLineItem,
    )
    grn_lines = list(
        GoodsReceiptNoteLineItem.objects
        .filter(batch=batch)
        .select_related('po_line_item')[:2]
    )
    if len(grn_lines) == 1:
        return grn_lines[0]
    return None


def resolve_line_sources(line, consumed_layers=None, ledger_map=None):
    """
    Work out where a transfer line's stock came from.

    Returns [(grn_line, quantity, unit_cost, basis), ...] — empty when provenance is
    unknowable. The quantities sum to the portion of `line.quantity` that could be traced.
    """
    line_cost = line.unit_cost or _ZERO

    # 1. FIFO — exactly the layers the costing engine consumed, each at its own cost.
    if consumed_layers:
        out = []
        for layer, qty_taken in consumed_layers:
            grn_line = _grn_line_from_layer(layer, ledger_map)
            if grn_line is not None and (qty_taken or _ZERO) > _ZERO:
                out.append((grn_line, qty_taken, layer.unit_cost or _ZERO,
                            SourceLinkBasis.FIFO_LAYER))
        if out:
            return out

    # 2. Batch — the receipt that brought this batch in.
    grn_line = _grn_line_from_batch(getattr(line, 'batch', None))
    if grn_line is not None:
        return [(grn_line, line.quantity or _ZERO, line_cost, SourceLinkBasis.BATCH)]

    # 3. Commingled — no truthful answer exists.
    return []


def stamp_line(line, consumed_layers=None, ledger_map=None):
    """
    Resolve and persist one line's provenance: writes `StockTransferLineSource` rows and
    stamps the dominant receipt onto the transfer line itself.
    """
    sources = resolve_line_sources(line, consumed_layers, ledger_map)
    if not sources:
        # Leave grn_line null and the basis at its UNTRACEABLE default.
        return None

    StockTransferLineSource.objects.bulk_create([
        StockTransferLineSource(
            line=line, grn_line=grn_line, quantity=qty, unit_cost=unit_cost, basis=basis,
        )
        for grn_line, qty, unit_cost, basis in sources
    ])

    # The dominant receipt — the one that supplied the most units — represents the line.
    dominant_grn_line, _qty, _cost, basis = max(sources, key=lambda s: s[1] or _ZERO)
    po_line = getattr(dominant_grn_line, 'po_line_item', None)

    line.grn_line = dominant_grn_line
    line.purchase_order_line = po_line
    line.source_link_basis = basis
    line.save(update_fields=['grn_line', 'purchase_order_line', 'source_link_basis',
                             'last_updated_at'])
    return dominant_grn_line


def stamp_sources(transfer, per_line_layers=None):
    """
    Stamp provenance across every line of an approved transfer.

    `per_line_layers` maps line pk → [(cost_layer, qty_taken), ...] as reported by
    `StockMovementService.apply_out` (empty for weighted-average items).

    Provenance is a reporting concern, not part of the stock or GL posting: a failure here
    must not roll back an otherwise valid transfer, so it is logged and swallowed.
    """
    per_line_layers = per_line_layers or {}
    ledger_map = _build_ledger_map(per_line_layers)

    lines = transfer.line_items.select_related('item', 'batch').all()
    for line in lines:
        try:
            stamp_line(line, per_line_layers.get(line.pk), ledger_map)
        except Exception:
            logger.error(
                'Source stamping failed for stock transfer %s line %s',
                transfer.transfer_no, line.line_no, exc_info=True,
            )
            continue
