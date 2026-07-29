"""
A1 — Stock on Hand (Stock Status).

Answers *"what do I hold right now, and how much of it is actually usable?"*

Read straight off ``WarehouseStockBalance``, which is the maintained source of
truth for current on-hand per (item, warehouse, bin, batch, status). Only the
AVAILABLE bucket is consumable — QUARANTINE and REJECTED are reported but never
folded into usable stock, and Available-to-Promise is on-hand minus open
reservations.
"""

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import localtime, now

from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal, truthy,
)

STATUS_LABELS = dict(StockStatus.choices)

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.1, excel_width=32),
    column('sku', 'SKU', width=1.1, excel_width=16),
    column('category', 'Category', width=1.3, excel_width=20),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('bin', 'Bin', width=0.8, excel_width=12),
    column('batch', 'Batch', width=0.9, excel_width=14),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
    column('uom', 'UoM', width=0.6, align='center', excel_width=9),
    column('quantity', 'On-hand Qty', FMT_NUMBER, width=1.1),
    column('reserved', 'Reserved', FMT_NUMBER, width=1.0),
    # Definitional: ATP is on-hand minus open reservations — safe to make live.
    column('available', 'Available (ATP)', FMT_NUMBER, width=1.2,
           formula='={quantity}-{reserved}'),
    # The stored bucket value is authoritative (FIFO layers need not equal
    # qty x average), so the unit cost is the derived figure, not the value.
    column('avg_cost', 'Avg Unit Cost', FMT_MONEY, width=1.1,
           formula='=IF({quantity}=0,0,{value}/{quantity})'),
    column('value', 'Stock Value', FMT_MONEY, width=1.3),
]


class StockOnHandReport(BaseInventoryReport):

    REPORT_NAME = 'Stock on Hand'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Stock on Hand'

    # ── query ───────────────────────────────────────────────────────────────
    def _queryset(self, params, company):
        queryset = (WarehouseStockBalance.objects
                    .filter(company=company)
                    .select_related('item', 'item__base_uom', 'item__sub_category__category',
                                    'warehouse', 'bin', 'batch'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)

        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)

        stock_status = params.get('stock_status')
        if stock_status:
            queryset = queryset.filter(stock_status=stock_status)

        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))

        # Zero-quantity buckets are noise on a stock-status report unless asked for.
        if not truthy(params.get('include_zero')):
            queryset = queryset.filter(quantity__gt=0)

        return queryset.order_by('item__name', 'warehouse__name', 'stock_status'), warehouse, category

    # ── rows ────────────────────────────────────────────────────────────────
    @staticmethod
    def _rows(queryset):
        rows = []
        for balance in queryset:
            item = balance.item
            rows.append({
                'item_name': item.name,
                'sku': item.sku,
                'category': getattr(getattr(item.sub_category, 'category', None), 'name', '') or '—',
                'warehouse': balance.warehouse.name,
                'bin': getattr(balance.bin, 'name', '') or '—',
                'batch': getattr(balance.batch, 'batch_number', '') or '—',
                'status': STATUS_LABELS.get(balance.stock_status, balance.stock_status),
                'uom': getattr(item.base_uom, 'symbol', '') or '',
                'quantity': balance.quantity or ZERO,
                'reserved': balance.reserved_quantity or ZERO,
                'available': (balance.quantity or ZERO) - (balance.reserved_quantity or ZERO),
                'avg_cost': balance.average_unit_cost or ZERO,
                'value': balance.total_value or ZERO,
            })
        return rows

    # ── breakdowns ──────────────────────────────────────────────────────────
    @staticmethod
    def _group(queryset, field, label_key, label_source=None):
        aggregated = (queryset.values(field)
                      .annotate(lines=Count('id'),
                                quantity=Coalesce(Sum('quantity'), Value(ZERO)),
                                value=Coalesce(Sum('total_value'), Value(ZERO)))
                      .order_by('-value'))
        rows = []
        for entry in aggregated:
            raw = entry[field]
            rows.append({
                label_key: (label_source(raw) if label_source else (raw or '—')),
                'lines': entry['lines'],
                'quantity': entry['quantity'],
                'value': entry['value'],
            })
        return rows

    def _status_breakdown(self, queryset):
        rows = self._group(queryset, 'stock_status', 'status',
                           label_source=lambda v: STATUS_LABELS.get(v, v or '—'))
        return breakdown_section(
            header='Stock by Quality Status',
            rows=rows,
            columns=[
                column('status', 'Status', width=1.4, excel_width=22),
                column('lines', 'Lines', FMT_INT, width=0.7,
                       excel_agg=countif('status', 'status')),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif('status', 'status', 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif('status', 'status', 'value')),
            ],
            chart=chart('donut', 'status', 'value', title='Value by Status'),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def _warehouse_breakdown(self, queryset):
        rows = self._group(queryset, 'warehouse__name', 'warehouse')
        return breakdown_section(
            header='Stock by Warehouse',
            rows=rows,
            columns=[
                column('warehouse', 'Warehouse', width=1.6, excel_width=26),
                column('lines', 'Lines', FMT_INT, width=0.7,
                       excel_agg=countif('warehouse', 'warehouse')),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif('warehouse', 'warehouse', 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif('warehouse', 'warehouse', 'value')),
            ],
            chart=chart('bar', 'warehouse', 'value', title='Value by Warehouse'),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def _category_breakdown(self, queryset):
        rows = self._group(queryset, 'item__sub_category__category__name', 'category')
        return breakdown_section(
            header='Stock by Item Category',
            rows=rows,
            columns=[
                column('category', 'Category', width=1.6, excel_width=26),
                column('lines', 'Lines', FMT_INT, width=0.7,
                       excel_agg=countif('category', 'category')),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif('category', 'category', 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif('category', 'category', 'value')),
            ],
            chart=chart('donut', 'category', 'value', title='Value by Category'),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    # ── assembly ────────────────────────────────────────────────────────────
    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, warehouse, category = self._queryset(params, company)

        rows = self._rows(queryset)
        totals = queryset.aggregate(
            quantity=Coalesce(Sum('quantity'), Value(ZERO)),
            reserved=Coalesce(Sum('reserved_quantity'), Value(ZERO)),
            value=Coalesce(Sum('total_value'), Value(ZERO)),
        )
        distinct_items = queryset.values('item_id').distinct().count()
        available = to_decimal(totals['quantity']) - to_decimal(totals['reserved'])

        stock_status = params.get('stock_status')
        info = {
            'company': company.company_name,
            'position_as_at': fmt_date(localtime(now()), '%d %b %Y, %I:%M %p'),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'stock_status': STATUS_LABELS.get(stock_status, 'All Statuses') if stock_status else 'All Statuses',
            'item_search': (params.get('search') or '').strip() or '—',
            'zero_stock_rows': 'Included' if truthy(params.get('include_zero')) else 'Excluded',
            'stock_lines': fmt_int(len(rows)),
        }

        sections = [
            cards_section([
                card('Distinct Items', fmt_int(distinct_items), color='primary', fmt=FMT_INT),
                card('Total On-hand Quantity', fmt_number(totals['quantity']),
                     color='info', excel_sum='quantity'),
                card('Reserved Quantity', fmt_number(totals['reserved']),
                     color='warning', excel_sum='reserved'),
                card('Total Stock Value', fmt_number(totals['value']),
                     color='success', excel_sum='value'),
            ]),
            info_section(info),
            self._status_breakdown(queryset),
            self._warehouse_breakdown(queryset),
            self._category_breakdown(queryset),
            table_section(
                header='Stock on Hand — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'reserved': 'sum',
                        'available': 'sum', 'value': 'sum'},
                empty_text='No stock balances match the selected filters.',
            ),
            note_section(
                'Only AVAILABLE stock is consumable. Quarantine (QC hold) and Rejected quantities '
                'are shown for completeness but cannot be issued, transferred or requisitioned. '
                'Available-to-Promise (ATP) is on-hand quantity less open reservations, and is the '
                'quantity a new demand may claim. Quantities are stated in each item\'s base unit '
                'of measure.',
                header='How to read this report',
            ),
        ]

        sub_title = f"As at {fmt_date(localtime(now()), '%d %b %Y')}"
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
