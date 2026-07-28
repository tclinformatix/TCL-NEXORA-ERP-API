"""
B3 — Item Stock Card (Bin Card).

The classic store ledger for a single item: every movement in date order with a
running balance carried down the page, headed by the item's master data. Printed
portrait because it is a narrow, per-item document that gets filed against the
item — not a wide analytical grid.
"""

from django.core.exceptions import ValidationError
from django.db.models import Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section,
    table_section, to_decimal,
)
from ..ledger_register.source_documents import SELECT_RELATED, source_document
from ..stock_summary.movement_groups import signed_quantity, signed_value

MOVEMENT_LABELS = dict(StockMovementType.choices)
STATUS_LABELS = dict(StockStatus.choices)

DETAIL_COLUMNS = [
    column('date', 'Date', 'date', width=1.0),
    column('particulars', 'Particulars', width=2.2, excel_width=32),
    column('document_no', 'Document No', width=1.4, excel_width=20),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('quantity_in', 'In', FMT_NUMBER, width=1.0),
    column('quantity_out', 'Out', FMT_NUMBER, width=1.0),
    column('balance_qty', 'Balance', FMT_NUMBER, width=1.1),
    column('unit_cost', 'Rate', FMT_MONEY, width=1.0),
    column('balance_value', 'Balance Value', FMT_MONEY, width=1.2),
]


class StockCardReport(BaseInventoryReport):

    REPORT_NAME = 'Item Stock Card'
    IS_LANDSCAPE = False           # portrait — a narrow per-item document
    SHEET_TITLE = 'Stock Card'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        item = self.ctx.resolve_item(params, company)
        if not item:
            raise ValidationError('Select an item to print its stock card.')
        warehouse = self.ctx.resolve_warehouse(params, company)
        date_from, date_to = self.ctx.date_range(params, default_days=90)

        base = InventoryStockLedger.objects.filter(company=company, item=item)
        if warehouse:
            base = base.filter(warehouse=warehouse)

        # Brought-forward balance: everything the ledger recorded before the window.
        brought_forward = base.filter(date__lt=date_from).values('movement_type').annotate(
            quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
            quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
            total_cost=Coalesce(Sum('total_cost'), Value(ZERO)))
        opening_qty = sum((to_decimal(signed_quantity(row)) for row in brought_forward), ZERO)
        opening_value = sum((to_decimal(signed_value(row)) for row in brought_forward), ZERO)

        entries = (base.filter(date__gte=date_from, date__lte=date_to)
                   .select_related(*SELECT_RELATED)
                   .order_by('date', 'created_at'))

        rows = [{
            'date': date_from,
            'particulars': 'Balance brought forward',
            'document_no': '—',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'quantity_in': ZERO,
            'quantity_out': ZERO,
            'balance_qty': opening_qty,
            'unit_cost': ZERO,
            'balance_value': opening_value,
        }]

        balance_qty, balance_value = opening_qty, opening_value
        total_in = total_out = ZERO
        for entry in entries:
            document_no, _document_type = source_document(entry)
            quantity_in = entry.quantity_in or ZERO
            quantity_out = entry.quantity_out or ZERO
            balance_qty += quantity_in - quantity_out
            balance_value += to_decimal(signed_value({
                'quantity_in': quantity_in, 'quantity_out': quantity_out,
                'total_cost': entry.total_cost or ZERO, 'movement_type': entry.movement_type}))
            total_in += quantity_in
            total_out += quantity_out
            rows.append({
                'date': entry.date,
                'particulars': MOVEMENT_LABELS.get(entry.movement_type, entry.movement_type),
                'document_no': document_no,
                'warehouse': entry.warehouse.name,
                'quantity_in': quantity_in,
                'quantity_out': quantity_out,
                'balance_qty': balance_qty,
                'unit_cost': entry.unit_cost or ZERO,
                'balance_value': balance_value,
            })

        current = self._current_position(company, item, warehouse)
        category = getattr(getattr(item.sub_category, 'category', None), 'name', '') or '—'

        info = {
            'item': item.name,
            'sku': item.sku,
            'category': category,
            'sub_category': getattr(item.sub_category, 'name', '') or '—',
            'base_unit': getattr(item.base_uom, 'symbol', '') or '—',
            'minimum_level': fmt_number(item.min_stock_level),
            'reorder_quantity': fmt_number(item.reorder_qty),
            'batch_tracked': 'Yes' if item.is_batch_tracked else 'No',
            'serial_tracked': 'Yes' if item.is_serial_tracked else 'No',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'movements': fmt_int(max(len(rows) - 1, 0)),
        }

        sections = [
            cards_section([
                card('Opening Balance', fmt_number(opening_qty), color='muted'),
                card('Received', fmt_number(total_in), color='success', excel_sum='quantity_in'),
                card('Issued', fmt_number(total_out), color='danger', excel_sum='quantity_out'),
                card('Closing Balance', fmt_number(balance_qty), color='primary'),
            ], header='Stock Card Summary'),
            info_section(info, header='Item Details'),
            breakdown_section(
                header='Balance Trend',
                rows=[row for row in rows if row['particulars'] != 'Balance brought forward'] or rows,
                columns=[
                    column('date', 'Date', 'date', width=1.2),
                    column('particulars', 'Movement', width=2.0, excel_width=28),
                    column('balance_qty', 'Balance', FMT_NUMBER, width=1.2),
                ],
                chart=chart('line', 'date', 'balance_qty', title='Balance Over Time'),
            ),
            table_section(
                header=f'Stock Card — {item.name} ({item.sku})',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity_in': 'sum', 'quantity_out': 'sum'},
                empty_text='No movement recorded for this item in the selected period.',
            ),
            note_section(
                'The first line carries the balance forward from every movement before the period '
                'start, so the card reconciles even for a short window. Balance is the running '
                'quantity after each movement in the item\'s base unit of measure. Rate is the '
                'unit cost recorded on that movement, not a revalued average. Where no warehouse '
                'is selected the card combines every location, so the balance is company-wide '
                f'stock of {item.sku}.',
                header='How to read the card',
            ),
        ]

        current_note = f' — on hand {fmt_number(current["quantity"])}' if current else ''
        sub_title = (f'{item.name} ({item.sku}) · {fmt_date(date_from)} – {fmt_date(date_to)}'
                     f'{current_note}')
        return {'company': company, 'sub_title': sub_title, 'sections': sections}

    @staticmethod
    def _current_position(company, item, warehouse):
        queryset = WarehouseStockBalance.objects.filter(company=company, item=item)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        aggregate = queryset.aggregate(
            quantity=Coalesce(Sum('quantity'), Value(ZERO)),
            value=Coalesce(Sum('total_value'), Value(ZERO)))
        return aggregate if aggregate['quantity'] is not None else None
