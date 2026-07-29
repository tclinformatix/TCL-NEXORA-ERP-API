"""
C3 — Physical Count Variance.

Answers *"how accurate are my books against the floor?"*

Two things make this report honest rather than flattering. First, accuracy is
measured by **line hit rate** — the share of counted lines that matched exactly —
not by netting gains against losses, because a store that is 100 units over on
one item and 100 short on another has a serious control problem and a net
variance of zero. Second, gains and losses are reported separately for the same
reason, and only netted once both are visible.

A physical count moves no stock. It records what was found; the adjustment it
spawns is what actually posts to the ledger and the GL. The Adjustment Ref
column is therefore the audit link between the two, and a variance with no
adjustment is a variance nobody has actioned yet.
"""

from decimal import Decimal

from django.db.models import Q

from inventory_management.stock_adjustment.models import (
    PhysicalCountLineItem, StockAdjustmentLineItem,
)
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

COUNT_STATUS_LABELS = {'DRAFT': 'Draft', 'COUNTED': 'Counted', 'ADJUSTED': 'Adjustment Generated'}

GAIN = 'Gain (found more than booked)'
LOSS = 'Loss (found less than booked)'
EXACT = 'Exact match'

DETAIL_COLUMNS = [
    column('count_no', 'Count No', width=1.3, excel_width=20),
    column('date', 'Count Date', 'date', width=0.9),
    column('warehouse', 'Warehouse', width=1.3, excel_width=22),
    column('item_name', 'Item', width=1.9, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('system_qty', 'System Qty', FMT_NUMBER, width=1.0),
    column('counted_qty', 'Counted Qty', FMT_NUMBER, width=1.0),
    column('variance_qty', 'Variance Qty', FMT_NUMBER, width=1.0,
           formula='={counted_qty}-{system_qty}'),
    column('variance_pct', 'Variance %', FMT_PERCENT, width=0.9,
           formula='=IF({system_qty}=0,0,{variance_qty}/{system_qty}*100)'),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('variance_value', 'Variance Value', FMT_MONEY, width=1.2,
           formula='={variance_qty}*{unit_cost}'),
    column('outcome', 'Outcome', width=1.8, align='center', excel_width=28),
    column('adjustment_no', 'Adjustment Ref', width=1.3, excel_width=20),
    column('status', 'Count Status', width=1.1, align='center', excel_width=18),
]


class CountVarianceReport(BaseInventoryReport):

    REPORT_NAME = 'Physical Count Variance'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Count Variance'

    def _queryset(self, params, company, date_from, date_to):
        queryset = (PhysicalCountLineItem.objects
                    .filter(physical_count__company=company,
                            physical_count__count_date__gte=date_from,
                            physical_count__count_date__lte=date_to)
                    .select_related('physical_count', 'physical_count__warehouse',
                                    'item', 'item__base_uom',
                                    'item__sub_category__category'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(physical_count__warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        status = params.get('count_status')
        if status:
            queryset = queryset.filter(physical_count__status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
                | Q(physical_count__count_no__icontains=search))
        return (queryset.order_by('-physical_count__count_date',
                                  'physical_count__count_no', 'line_no'),
                warehouse, category, status)

    @staticmethod
    def _adjustment_costs(count_ids):
        """
        (count, item) → the adjustment line that posted the variance.

        The adjustment carries the cost the variance was actually booked at, so
        it is the correct valuation whenever it exists — using today's average
        instead would restate a historic count.
        """
        if not count_ids:
            return {}
        mapping = {}
        for line in (StockAdjustmentLineItem.objects
                     .filter(stock_adjustment__physical_count_id__in=count_ids)
                     .select_related('stock_adjustment')):
            key = (line.stock_adjustment.physical_count_id, line.item_id)
            mapping.setdefault(key, (line.unit_cost or ZERO,
                                     line.stock_adjustment.adjustment_no))
        return mapping

    @staticmethod
    def _current_costs(company, item_ids, warehouse_ids):
        """
        Fallback valuation: the weighted-average cost of the item in that
        warehouse right now, used only when the count has not been adjusted yet.
        """
        if not item_ids:
            return {}
        costs = {}
        for row in (WarehouseStockBalance.objects
                    .filter(company=company, stock_status=StockStatus.AVAILABLE,
                            item_id__in=item_ids, warehouse_id__in=warehouse_ids)
                    .values('item_id', 'warehouse_id', 'quantity', 'total_value')):
            key = (row['item_id'], row['warehouse_id'])
            quantity, value = costs.get(key, (ZERO, ZERO))
            costs[key] = (quantity + to_decimal(row['quantity']),
                          value + to_decimal(row['total_value']))
        return {key: (value / quantity if quantity else ZERO)
                for key, (quantity, value) in costs.items()}

    def _rows(self, queryset, company):
        lines = list(queryset)
        adjustments = self._adjustment_costs({line.physical_count_id for line in lines})
        fallback = self._current_costs(
            company,
            {line.item_id for line in lines},
            {line.physical_count.warehouse_id for line in lines})

        rows = []
        for line in lines:
            count = line.physical_count
            system = to_decimal(line.system_quantity)
            counted = to_decimal(line.counted_quantity)
            variance = to_decimal(line.variance) if line.variance is not None else counted - system

            unit_cost, adjustment_no = adjustments.get(
                (count.id, line.item_id),
                (fallback.get((line.item_id, count.warehouse_id), ZERO), ''))

            rows.append({
                'count_no': count.count_no,
                'date': count.count_date,
                'warehouse': count.warehouse.name,
                'item_name': line.item.name,
                'sku': line.item.sku,
                'uom': getattr(line.item.base_uom, 'symbol', '') or '',
                'category': getattr(getattr(line.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'system_qty': system,
                'counted_qty': counted,
                'variance_qty': variance,
                'variance_pct': float(variance / system * 100) if system else 0.0,
                'unit_cost': unit_cost,
                'variance_value': variance * unit_cost,
                'abs_variance_value': abs(variance * unit_cost),
                'outcome': GAIN if variance > 0 else LOSS if variance < 0 else EXACT,
                'adjustment_no': adjustment_no or '— (not actioned)',
                'status': COUNT_STATUS_LABELS.get(count.status, count.status),
            })
        rows.sort(key=lambda row: to_decimal(row['abs_variance_value']), reverse=True)
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'variance_qty': ZERO,
                'variance_value': ZERO, 'abs_variance_value': ZERO})
            entry['lines'] += 1
            entry['variance_qty'] += to_decimal(row['variance_qty'])
            entry['variance_value'] += to_decimal(row['variance_value'])
            entry['abs_variance_value'] += to_decimal(row['abs_variance_value'])
        return sorted(buckets.values(),
                      key=lambda entry: entry['abs_variance_value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=1.9, excel_width=30),
                column('lines', 'Lines', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('variance_qty', 'Variance Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'variance_qty')),
                column('variance_value', 'Net Variance Value', FMT_MONEY, width=1.3,
                       excel_agg=sumif(key, key, 'variance_value')),
                column('abs_variance_value', 'Gross Variance Value', FMT_MONEY, width=1.3,
                       excel_agg=sumif(key, key, 'abs_variance_value')),
            ],
            chart=chart(chart_kind, key, 'abs_variance_value', title=header),
            share_column='abs_variance_value',
            totals={'variance_qty': 'sum', 'variance_value': 'sum',
                    'abs_variance_value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=90)
        queryset, warehouse, category, status = self._queryset(
            params, company, date_from, date_to)
        rows = self._rows(queryset, company)

        gain_value = sum((to_decimal(row['variance_value']) for row in rows
                          if row['outcome'] == GAIN), ZERO)
        loss_value = sum((to_decimal(row['variance_value']) for row in rows
                          if row['outcome'] == LOSS), ZERO)
        exact_lines = sum(1 for row in rows if row['outcome'] == EXACT)
        accuracy = (Decimal(exact_lines) / Decimal(len(rows)) * 100) if rows else ZERO
        counts = queryset.values('physical_count_id').distinct().count()
        unactioned = sum(1 for row in rows
                         if row['outcome'] != EXACT and row['adjustment_no'].startswith('—'))

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'count_status': COUNT_STATUS_LABELS.get(status, 'All Statuses'),
            'counts_performed': fmt_int(counts),
            'lines_counted': fmt_int(len(rows)),
            'variances_not_yet_actioned': fmt_int(unactioned),
        }

        sections = [
            cards_section([
                card('Lines Counted', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Count Accuracy', f'{accuracy:,.1f}%', color='info', fmt=FMT_PERCENT),
                card('Gain Value (+)', fmt_number(gain_value), color='success'),
                card('Loss Value (-)', fmt_number(abs(loss_value)), color='danger'),
            ], header='Count Accuracy and Value Variance'),
            info_section(info),
            self._breakdown(rows, 'Variance by Outcome', 'outcome', 'Outcome', 'donut'),
            self._breakdown(rows, 'Variance by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            self._breakdown(rows, 'Variance by Item Category', 'category', 'Category', 'bar'),
            self._breakdown(rows, 'Variance by Count Sheet', 'count_no', 'Count No', 'bar'),
            table_section(
                header='Count Variance — Detail (largest absolute value first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'system_qty': 'sum', 'counted_qty': 'sum', 'variance_qty': 'sum',
                        'variance_value': 'sum'},
                empty_text='No physical counts were performed in the selected period.',
            ),
            note_section(
                'Count Accuracy is the share of counted lines that matched the system exactly. It '
                'is deliberately not derived from net value: a store 100 units over on one item and '
                '100 short on another nets to zero while having two control failures. For the same '
                'reason gains and losses are shown separately, and breakdowns rank by gross '
                '(absolute) variance while still reporting the net. Variance is valued at the cost '
                'the spawned adjustment booked it at; where a count has not yet been adjusted, '
                'today\'s weighted-average cost is used as an indication and the Adjustment Ref '
                'reads "not actioned" — those lines have changed no stock and no GL balance yet, '
                'because a count records what was found while only the adjustment posts it.',
                header='How accuracy and variance value are measured',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
