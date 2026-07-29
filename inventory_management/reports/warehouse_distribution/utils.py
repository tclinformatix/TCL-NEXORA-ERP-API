"""
A4 — Warehouse & Bin Stock Distribution.

Answers *"how is stock spread across warehouses and bins, and which locations
carry the weight?"* — the report a store manager uses to plan space, and the one
that exposes stock sitting in an un-binned default bucket.
"""

from django.db.models import Count, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import localtime, now

from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance
from inventory_management.warehouse_management.models import Warehouse

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockStatus.choices)
WAREHOUSE_TYPES = dict(Warehouse.WAREHOUSE_TYPES) if hasattr(Warehouse, 'WAREHOUSE_TYPES') else {}

UNBINNED = 'Un-binned (warehouse default)'

DETAIL_COLUMNS = [
    column('warehouse', 'Warehouse', width=1.8, excel_width=26),
    column('warehouse_type', 'Type', width=1.0, align='center', excel_width=14),
    column('project', 'Project', width=1.5, excel_width=24),
    column('bin', 'Bin / Location', width=1.5, excel_width=22),
    column('status', 'Status', width=1.1, align='center', excel_width=14),
    column('items', 'Distinct Items', FMT_INT, width=1.0),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.1),
    column('value', 'Value', FMT_MONEY, width=1.2),
    column('share', '% of Company Value', FMT_PERCENT, width=1.2,
           formula='=IF(SUM({@value})=0,0,{value}/SUM({@value})*100)'),
]


class WarehouseDistributionReport(BaseInventoryReport):

    REPORT_NAME = 'Warehouse and Bin Distribution'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Warehouse Distribution'

    def _queryset(self, params, company):
        queryset = (WarehouseStockBalance.objects
                    .filter(company=company, quantity__gt=0)
                    .select_related('warehouse', 'warehouse__project', 'bin'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        stock_status = params.get('stock_status')
        if stock_status:
            queryset = queryset.filter(stock_status=stock_status)
        return queryset, warehouse, category, stock_status

    @staticmethod
    def _rows(queryset, grand_total):
        aggregated = (queryset
                      .values('warehouse__name', 'warehouse__warehouse_type',
                              'warehouse__project__project_name', 'bin__name', 'stock_status')
                      .annotate(items=Count('item_id', distinct=True),
                                quantity=Coalesce(Sum('quantity'), Value(ZERO)),
                                value=Coalesce(Sum('total_value'), Value(ZERO)))
                      .order_by('warehouse__name', 'bin__name', 'stock_status'))
        rows = []
        for entry in aggregated:
            value = entry['value'] or ZERO
            rows.append({
                'warehouse': entry['warehouse__name'] or '—',
                'warehouse_type': WAREHOUSE_TYPES.get(entry['warehouse__warehouse_type'],
                                                      entry['warehouse__warehouse_type'] or '—'),
                'project': entry['warehouse__project__project_name'] or '—',
                'bin': entry['bin__name'] or UNBINNED,
                'status': STATUS_LABELS.get(entry['stock_status'], entry['stock_status']),
                'items': entry['items'],
                'quantity': entry['quantity'] or ZERO,
                'value': value,
                'share': float(value / grand_total * 100) if grand_total else 0.0,
            })
        return rows

    @staticmethod
    def _roll_up(rows, key, label_key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                label_key: row[key], 'locations': 0, 'items': 0,
                'quantity': ZERO, 'value': ZERO})
            entry['locations'] += 1
            entry['items'] += row['items']
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['value'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, warehouse, category, stock_status = self._queryset(params, company)

        totals = queryset.aggregate(
            quantity=Coalesce(Sum('quantity'), Value(ZERO)),
            value=Coalesce(Sum('total_value'), Value(ZERO)),
        )
        grand_total = to_decimal(totals['value'])
        rows = self._rows(queryset, grand_total)

        warehouse_count = queryset.values('warehouse_id').distinct().count()
        bin_count = queryset.exclude(bin__isnull=True).values('bin_id').distinct().count()
        unbinned_value = sum((to_decimal(row['value']) for row in rows if row['bin'] == UNBINNED), ZERO)

        info = {
            'company': company.company_name,
            'position_as_at': fmt_date(localtime(now()), '%d %b %Y, %I:%M %p'),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'stock_status': STATUS_LABELS.get(stock_status, 'All Statuses') if stock_status else 'All Statuses',
            'storage_locations': fmt_int(len(rows)),
            'un_binned_value': fmt_number(unbinned_value),
            'total_value': fmt_number(grand_total),
        }

        sections = [
            cards_section([
                card('Warehouses Holding Stock', fmt_int(warehouse_count), color='primary', fmt=FMT_INT),
                card('Bins In Use', fmt_int(bin_count), color='info', fmt=FMT_INT),
                card('Distinct Items', fmt_int(queryset.values('item_id').distinct().count()),
                     color='muted', fmt=FMT_INT),
                card('Total Stock Value', fmt_number(grand_total), color='success', excel_sum='value'),
            ]),
            info_section(info),
            breakdown_section(
                header='Distribution by Warehouse',
                rows=self._roll_up(rows, 'warehouse', 'warehouse'),
                columns=[
                    column('warehouse', 'Warehouse', width=1.7, excel_width=26),
                    column('locations', 'Locations', FMT_INT, width=0.8),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('warehouse', 'warehouse', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('warehouse', 'warehouse', 'value')),
                ],
                chart=chart('bar', 'warehouse', 'value', title='Value by Warehouse'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Distribution by Warehouse Type',
                rows=self._roll_up(rows, 'warehouse_type', 'warehouse_type'),
                columns=[
                    column('warehouse_type', 'Warehouse Type', width=1.7, excel_width=24),
                    column('locations', 'Locations', FMT_INT, width=0.8),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('warehouse_type', 'warehouse_type', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('warehouse_type', 'warehouse_type', 'value')),
                ],
                chart=chart('donut', 'warehouse_type', 'value', title='Value by Warehouse Type'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Storage Locations — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'items': 'sum', 'quantity': 'sum', 'value': 'sum'},
                empty_text='No stock is held in any location for the selected filters.',
            ),
            note_section(
                f'"{UNBINNED}" is the default bucket a warehouse uses when a movement did not '
                'name a bin. It is valid stock, not an error — but a large un-binned value means '
                'put-away is not being recorded at bin level, which limits pick accuracy and makes '
                'a physical count harder to reconcile. Distinct Items counts unique items per '
                'location, so it does not add up across locations when the same item is stored in '
                'more than one place.',
                header='Reading the bin breakdown',
            ),
        ]

        sub_title = f"As at {fmt_date(localtime(now()), '%d %b %Y')}"
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
