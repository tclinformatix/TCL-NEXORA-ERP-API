"""
Movement traceability — "what stock received against this document has been transferred away?"

The stock-transfer counterpart of `material_issue_consumption_query`, and the reverse of
`stock_transfer_source_service`. Feeds the Stock Transfers panel on the Purchase Order and GRN
detail pages: a PO delivers stock into a warehouse, and that stock may leave either by being
consumed (material issue) or by being moved to another warehouse (stock transfer). Showing only
the first left half the story missing.

Permission note
---------------
Plain ORM queries, deliberately NOT an HTTP call into the stock-transfer API. Each host module
exposes its own endpoint over these functions gated by ITS OWN permission
(`purchase-order:view`, the GRN module's view), so a user who can see a purchase order can see
what moved off it without also needing `stock-transfer` grants.

`StockTransferLineSource` is the authoritative record of receipt-level movement — a FIFO
withdrawal can span several receipts, and only that table carries the full split. The
denormalised `StockTransferLineItem.grn_line` holds just the dominant receipt and is not used
here.
"""

from decimal import Decimal

from django.db.models import Sum, F, DecimalField, ExpressionWrapper

from inventory_management.stock_transfer.models import (
    StockTransferLineSource, StockTransferStatus,
)

_ZERO = Decimal('0')

# Only approved, unreversed transfers have actually moved anything.
_MOVED = dict(
    line__stock_transfer__status=StockTransferStatus.APPROVED,
    line__stock_transfer__is_reversed=False,
)


def _serialize_source_rows(rows):
    out = []
    for r in rows:
        st = r.line.stock_transfer
        je = st.journal_entry if st.journal_entry_id else None
        out.append({
            'stock_transfer_id': str(r.line.stock_transfer_id),
            'transfer_no': st.transfer_no,
            'transfer_date': st.transfer_date,
            'status': st.status,
            'status_display': st.get_status_display(),
            'source_warehouse_name': getattr(st.source_warehouse, 'name', None),
            'destination_warehouse_name': getattr(st.destination_warehouse, 'name', None),
            'line_no': r.line.line_no,
            'item_sku': getattr(r.line.item, 'sku', None),
            'item_name': getattr(r.line.item, 'name', None),
            'grn_no': getattr(getattr(r.grn_line, 'grn', None), 'grn_no', None),
            'grn_line_no': getattr(r.grn_line, 'line_no', None),
            'quantity': r.quantity,
            'unit_cost': r.unit_cost,
            'total_cost': (r.quantity or _ZERO) * (r.unit_cost or _ZERO),
            'basis': r.basis,
            'is_reversed': st.is_reversed,
            # Reclassification voucher for this transfer (repeated across the transfer's rows).
            'journal_entry': str(st.journal_entry_id) if st.journal_entry_id else None,
            'journal_doc_no': getattr(je, 'doc_no', None),
            'journal_entry_status': getattr(je, 'status', None),
        })
    return out


def _source_queryset(**filters):
    return (
        StockTransferLineSource.objects
        .filter(**_MOVED, **filters)
        .select_related(
            'grn_line__grn',
            'line__item',
            'line__stock_transfer__source_warehouse',
            'line__stock_transfer__destination_warehouse',
            'line__stock_transfer__journal_entry',
        )
        .order_by('-line__stock_transfer__transfer_date', 'line__line_no')
    )


def _totals(qs):
    agg = qs.aggregate(
        total_quantity=Sum('quantity'),
        total_value=Sum(
            ExpressionWrapper(
                F('quantity') * F('unit_cost'),
                output_field=DecimalField(max_digits=18, decimal_places=3),
            )
        ),
    )
    return {
        'total_quantity': agg['total_quantity'] or _ZERO,
        'total_value': agg['total_value'] or _ZERO,
    }


def transfers_for_purchase_order(purchase_order):
    """Everything transferred out of the stock received against this PO."""
    qs = _source_queryset(grn_line__po_line_item__purchase_order=purchase_order)
    return {'rows': _serialize_source_rows(qs), 'totals': _totals(qs)}


def transfers_for_grn(grn):
    """Everything transferred out of the stock received on this GRN."""
    qs = _source_queryset(grn_line__grn=grn)
    return {'rows': _serialize_source_rows(qs), 'totals': _totals(qs)}
