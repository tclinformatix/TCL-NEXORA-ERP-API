"""
B2 — Stock Ledger / Movement Register.

The line-by-line audit trail: every movement in the period with its source
document, the quality bucket it affected, its cost and the running balance the
ledger carried after it. This is the report an auditor asks for when a balance
is questioned.
"""

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, truthy,
)
from ..stock_summary.movement_groups import GROUP_LABELS, group_of
from .source_documents import SELECT_RELATED, source_document, voucher_no

MOVEMENT_LABELS = dict(StockMovementType.choices)
STATUS_LABELS = dict(StockStatus.choices)

# A register this wide is already at the limit of a landscape page; capping it
# keeps the PDF usable and pushes a genuinely huge pull to the Excel export.
MAX_ROWS = 3000

DETAIL_COLUMNS = [
    column('date', 'Date', 'date', width=0.9),
    column('movement_type', 'Movement Type', width=1.9, excel_width=30),
    column('document_type', 'Source', width=1.0, excel_width=16),
    column('document_no', 'Document No', width=1.3, excel_width=20),
    column('item_name', 'Item', width=1.8, excel_width=28),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('warehouse', 'Warehouse', width=1.2, excel_width=20),
    column('bin', 'Bin', width=0.7, excel_width=12),
    column('batch', 'Batch', width=0.8, excel_width=14),
    column('status', 'Bucket', width=0.9, align='center', excel_width=13),
    column('quantity_in', 'Qty In', FMT_NUMBER, width=0.9),
    column('quantity_out', 'Qty Out', FMT_NUMBER, width=0.9),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=0.9),
    column('total_cost', 'Total Cost', FMT_MONEY, width=1.0),
    column('running_quantity', 'Running Qty', FMT_NUMBER, width=1.0),
    column('running_value', 'Running Value', FMT_MONEY, width=1.1),
    column('voucher_no', 'GL Voucher', width=1.0, excel_width=16),
]


class LedgerRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'Stock Ledger Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Ledger Register'

    def _queryset(self, params, company):
        queryset = (InventoryStockLedger.objects.filter(company=company)
                    .select_related(*SELECT_RELATED))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)

        movement_type = params.get('movement_type')
        if movement_type:
            queryset = queryset.filter(movement_type=movement_type)
        stock_status = params.get('stock_status')
        if stock_status:
            queryset = queryset.filter(stock_status=stock_status)

        # Reversals are part of the audit trail, so they are shown by default;
        # excluding them answers "what actually stuck?".
        if truthy(params.get('exclude_reversals')):
            queryset = queryset.filter(is_reversal=False)

        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))
        return queryset, warehouse, category, movement_type, stock_status

    @staticmethod
    def _rows(queryset):
        rows = []
        for entry in queryset[:MAX_ROWS]:
            document_no, document_type = source_document(entry)
            rows.append({
                'date': entry.date,
                'movement_type': MOVEMENT_LABELS.get(entry.movement_type, entry.movement_type),
                'document_type': document_type,
                'document_no': document_no,
                'item_name': entry.item.name,
                'sku': entry.item.sku,
                'warehouse': entry.warehouse.name,
                'bin': getattr(entry.bin, 'name', '') or '—',
                'batch': getattr(entry.batch, 'batch_number', '') or '—',
                'status': STATUS_LABELS.get(entry.stock_status, entry.stock_status),
                'quantity_in': entry.quantity_in or ZERO,
                'quantity_out': entry.quantity_out or ZERO,
                'unit_cost': entry.unit_cost or ZERO,
                'total_cost': entry.total_cost or ZERO,
                'running_quantity': entry.running_quantity or ZERO,
                'running_value': entry.running_value or ZERO,
                'voucher_no': voucher_no(entry),
            })
        return rows

    @staticmethod
    def _by_movement_type(queryset):
        rows = (queryset.values('movement_type')
                .annotate(entries=Count('id'),
                          quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          value=Coalesce(Sum('total_cost'), Value(ZERO)))
                .order_by('-value'))
        return [{
            'movement_type': MOVEMENT_LABELS.get(row['movement_type'], row['movement_type']),
            'group': GROUP_LABELS[group_of(row['movement_type'])[0]],
            'entries': row['entries'],
            'quantity_in': row['quantity_in'] or ZERO,
            'quantity_out': row['quantity_out'] or ZERO,
            'value': row['value'] or ZERO,
        } for row in rows]

    @staticmethod
    def _by_warehouse(queryset):
        rows = (queryset.values('warehouse__name')
                .annotate(entries=Count('id'),
                          quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          value=Coalesce(Sum('total_cost'), Value(ZERO)))
                .order_by('-value'))
        return [{
            'warehouse': row['warehouse__name'] or '—',
            'entries': row['entries'],
            'quantity_in': row['quantity_in'] or ZERO,
            'quantity_out': row['quantity_out'] or ZERO,
            'value': row['value'] or ZERO,
        } for row in rows]

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, warehouse, category, movement_type, stock_status = self._queryset(params, company)
        date_from, date_to = self.ctx.date_range(params, default_days=30)
        queryset = queryset.filter(date__gte=date_from, date__lte=date_to).order_by(
            'date', 'item__name', 'created_at')

        totals = queryset.aggregate(
            entries=Count('id'),
            quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
            quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
            value=Coalesce(Sum('total_cost'), Value(ZERO)),
        )
        rows = self._rows(queryset)
        truncated = totals['entries'] > len(rows)

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'movement_type': MOVEMENT_LABELS.get(movement_type, 'All Movement Types'),
            'quality_bucket': STATUS_LABELS.get(stock_status, 'All Buckets'),
            'reversals': 'Excluded' if truthy(params.get('exclude_reversals')) else 'Included',
            'ledger_entries': fmt_int(totals['entries']),
        }
        if truncated:
            info['note'] = (f'Showing the first {fmt_int(MAX_ROWS)} entries — '
                            'narrow the filters or use the Excel export for the full set.')

        sections = [
            cards_section([
                card('Ledger Entries', fmt_int(totals['entries']), color='primary', fmt=FMT_INT),
                card('Quantity In', fmt_number(totals['quantity_in']),
                     color='success', excel_sum='quantity_in'),
                card('Quantity Out', fmt_number(totals['quantity_out']),
                     color='danger', excel_sum='quantity_out'),
                card('Value Moved', fmt_number(totals['value']),
                     color='info', excel_sum='total_cost'),
            ]),
            info_section(info),
            breakdown_section(
                header='Activity by Movement Type',
                rows=self._by_movement_type(queryset),
                columns=[
                    column('movement_type', 'Movement Type', width=1.9, excel_width=32),
                    column('group', 'Rolls Up To', width=1.1, excel_width=20),
                    column('entries', 'Entries', FMT_INT, width=0.8,
                           excel_agg=countif('movement_type', 'movement_type')),
                    column('quantity_in', 'Qty In', FMT_NUMBER, width=1.0,
                           excel_agg=sumif('movement_type', 'movement_type', 'quantity_in')),
                    column('quantity_out', 'Qty Out', FMT_NUMBER, width=1.0,
                           excel_agg=sumif('movement_type', 'movement_type', 'quantity_out')),
                    column('value', 'Value', FMT_MONEY, width=1.1,
                           excel_agg=sumif('movement_type', 'movement_type', 'total_cost')),
                ],
                chart=chart('bar', 'movement_type', 'value', title='Value by Movement Type'),
                share_column='value',
                totals={'quantity_in': 'sum', 'quantity_out': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Activity by Warehouse',
                rows=self._by_warehouse(queryset),
                columns=[
                    column('warehouse', 'Warehouse', width=1.8, excel_width=26),
                    column('entries', 'Entries', FMT_INT, width=0.8,
                           excel_agg=countif('warehouse', 'warehouse')),
                    column('quantity_in', 'Qty In', FMT_NUMBER, width=1.0,
                           excel_agg=sumif('warehouse', 'warehouse', 'quantity_in')),
                    column('quantity_out', 'Qty Out', FMT_NUMBER, width=1.0,
                           excel_agg=sumif('warehouse', 'warehouse', 'quantity_out')),
                    column('value', 'Value', FMT_MONEY, width=1.1,
                           excel_agg=sumif('warehouse', 'warehouse', 'total_cost')),
                ],
                chart=chart('bar', 'warehouse', 'value', title='Value by Warehouse'),
                share_column='value',
                totals={'quantity_in': 'sum', 'quantity_out': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Movement Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity_in': 'sum', 'quantity_out': 'sum', 'total_cost': 'sum'},
                empty_text='No ledger movement in the selected period.',
            ),
            note_section(
                'Running Qty and Running Value are the balances the ledger carried for that '
                '(item, warehouse) immediately after the entry, so the last entry for a pair '
                'should equal its Stock on Hand line. Total Cost is always stated positive — read '
                'the direction from the Qty In / Qty Out columns. Value Adjustment entries carry '
                'cost with no quantity: they are write-downs, not physical movement. The GL '
                'Voucher column links the movement to the journal entry it posted.',
                header='Reading the register',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
