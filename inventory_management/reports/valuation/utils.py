"""
A2 — Inventory Valuation.

Answers *"what is my inventory worth, on what basis, and where does the value sit?"*

Value comes from the maintained bucket value on ``WarehouseStockBalance``; the
valuation basis is the item's override falling back to its category's method, so
the report states the basis it is reporting on rather than implying one.
"""

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import localtime, now

from inventory_management.models import ValuationMethods
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockStatus.choices)
METHOD_LABELS = dict(ValuationMethods.choices)

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.1, excel_width=32),
    column('sku', 'SKU', width=1.1, excel_width=16),
    column('category', 'Category', width=1.4, excel_width=22),
    column('method', 'Valuation Basis', width=1.3, align='center', excel_width=18),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
    column('uom', 'UoM', width=0.6, align='center', excel_width=9),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.1),
    column('avg_cost', 'Unit Cost', FMT_MONEY, width=1.1,
           formula='=IF({quantity}=0,0,{value}/{quantity})'),
    column('value', 'Value', FMT_MONEY, width=1.3),
    column('share', '% of Total', FMT_PERCENT, width=1.0,
           formula='=IF(SUM({@value})=0,0,{value}/SUM({@value})*100)'),
]


class ValuationReport(BaseInventoryReport):

    REPORT_NAME = 'Inventory Valuation'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Inventory Valuation'

    def _queryset(self, params, company):
        queryset = (WarehouseStockBalance.objects
                    .filter(company=company, quantity__gt=0)
                    .select_related('item', 'item__base_uom',
                                    'item__sub_category__category', 'warehouse'))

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

        return queryset.order_by('-total_value'), warehouse, category

    @staticmethod
    def _method_of(item):
        """Item override wins; otherwise the category's declared method."""
        method = item.valuation_method_override or getattr(
            getattr(item.sub_category, 'category', None), 'valuation_method', None)
        return METHOD_LABELS.get(method, method or '—')

    def _rows(self, queryset, grand_total):
        rows = []
        for balance in queryset:
            item = balance.item
            value = balance.total_value or ZERO
            rows.append({
                'item_name': item.name,
                'sku': item.sku,
                'category': getattr(getattr(item.sub_category, 'category', None), 'name', '') or '—',
                'method': self._method_of(item),
                'warehouse': balance.warehouse.name,
                'status': STATUS_LABELS.get(balance.stock_status, balance.stock_status),
                'uom': getattr(item.base_uom, 'symbol', '') or '',
                'quantity': balance.quantity or ZERO,
                'avg_cost': balance.average_unit_cost or ZERO,
                'value': value,
                'share': float(value / grand_total * 100) if grand_total else 0.0,
            })
        return rows

    @staticmethod
    def _group(queryset, field, label_key, label_source=None):
        aggregated = (queryset.values(field)
                      .annotate(lines=Count('id'),
                                quantity=Coalesce(Sum('quantity'), Value(ZERO)),
                                value=Coalesce(Sum('total_value'), Value(ZERO)))
                      .order_by('-value'))
        return [{
            label_key: (label_source(entry[field]) if label_source else (entry[field] or '—')),
            'lines': entry['lines'],
            'quantity': entry['quantity'],
            'value': entry['value'],
        } for entry in aggregated]

    def _breakdown(self, rows, header, label_key, label, chart_kind, criteria_column):
        return breakdown_section(
            header=header,
            rows=rows,
            columns=[
                column(label_key, label, width=1.6, excel_width=26),
                column('lines', 'Lines', FMT_INT, width=0.7,
                       excel_agg=countif(label_key, criteria_column)),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(label_key, criteria_column, 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(label_key, criteria_column, 'value')),
            ],
            chart=chart(chart_kind, label_key, 'value', title=header),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def _method_rows(self, rows):
        """Valuation basis is derived per item, so roll it up off the built rows."""
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['method'], {'method': row['method'], 'lines': 0,
                                                        'quantity': ZERO, 'value': ZERO})
            bucket['lines'] += 1
            bucket['quantity'] += to_decimal(row['quantity'])
            bucket['value'] += to_decimal(row['value'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, warehouse, category = self._queryset(params, company)

        totals = queryset.aggregate(
            quantity=Coalesce(Sum('quantity'), Value(ZERO)),
            value=Coalesce(Sum('total_value'), Value(ZERO)),
        )
        grand_total = to_decimal(totals['value'])
        rows = self._rows(queryset, grand_total)

        by_status = {entry['stock_status']: entry for entry in queryset.values('stock_status').annotate(
            value=Coalesce(Sum('total_value'), Value(ZERO)))}
        available_value = to_decimal(by_status.get(StockStatus.AVAILABLE, {}).get('value'))
        quarantine_value = to_decimal(by_status.get(StockStatus.QUARANTINE, {}).get('value'))
        rejected_value = to_decimal(by_status.get(StockStatus.REJECTED, {}).get('value'))

        info = {
            'company': company.company_name,
            'valued_as_at': fmt_date(localtime(now()), '%d %b %Y, %I:%M %p'),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'stock_status': STATUS_LABELS.get(params.get('stock_status'), 'All Statuses'),
            'item_search': (params.get('search') or '').strip() or '—',
            'valued_lines': fmt_int(len(rows)),
            'distinct_items': fmt_int(queryset.values('item_id').distinct().count()),
        }

        sections = [
            cards_section([
                card('Total Inventory Value', fmt_number(grand_total),
                     color='primary', excel_sum='value'),
                card('Available (Usable) Value', fmt_number(available_value), color='success'),
                card('Quarantine (QC Hold) Value', fmt_number(quarantine_value), color='warning'),
                card('Rejected Value', fmt_number(rejected_value), color='danger'),
            ]),
            info_section(info),
            self._breakdown(
                self._group(queryset, 'stock_status', 'status',
                            label_source=lambda v: STATUS_LABELS.get(v, v or '—')),
                'Value by Quality Status', 'status', 'Status', 'donut', 'status'),
            self._breakdown(
                self._group(queryset, 'item__sub_category__category__name', 'category'),
                'Value by Item Category', 'category', 'Category', 'donut', 'category'),
            self._breakdown(
                self._group(queryset, 'warehouse__name', 'warehouse'),
                'Value by Warehouse', 'warehouse', 'Warehouse', 'bar', 'warehouse'),
            breakdown_section(
                header='Value by Valuation Basis',
                rows=self._method_rows(rows),
                columns=[
                    column('method', 'Valuation Basis', width=1.6, excel_width=24),
                    column('lines', 'Lines', FMT_INT, width=0.7,
                           excel_agg=countif('method', 'method')),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('method', 'method', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('method', 'method', 'value')),
                ],
                chart=chart('donut', 'method', 'value', title='Value by Valuation Basis'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Inventory Valuation — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'value': 'sum'},
                empty_text='No valued stock matches the selected filters.',
            ),
            note_section(
                'Value is the carried value of each stock bucket. Unit cost shown is the derived '
                'value per unit (value ÷ quantity), which for FIFO items reflects the blend of the '
                'cost layers still on hand rather than any single purchase price. The valuation '
                'basis column states the method actually applied: the item override where one is '
                'set, otherwise the item category\'s method. Zero-quantity buckets are excluded.',
                header='Basis of valuation',
            ),
        ]

        sub_title = f"Valued as at {fmt_date(localtime(now()), '%d %b %Y')}"
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
