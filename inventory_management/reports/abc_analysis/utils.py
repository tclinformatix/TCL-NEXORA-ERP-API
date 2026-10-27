"""
D1 — ABC Analysis (Pareto).

Answers *"which few items drive most of my spend?"*

Classification is on **consumption value over the period**, not on stock held:
ABC exists to direct control effort at what actually flows through the store, and
an expensive item that never moves is a dead-stock problem (C2), not a class-A
item. Items are ranked by consumption value, and the class is taken from the
cumulative share — A up to 80%, B up to 95%, C the remainder — which is the same
rule the module's ABC dashboard already applies, so the two agree.

``VALUE_ADJUSTMENT_OUT`` is deliberately excluded: it carries value but no
quantity, so it is a revaluation rather than consumption and would otherwise
promote an item into class A for having been written down.
"""

from django.db.models import F, Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

# Mirrors ``analytics_utils._CONSUMPTION_TYPES`` so this report and the ABC
# dashboard classify on exactly the same movements.
CONSUMPTION_TYPES = [
    StockMovementType.MATERIAL_ISSUE_OUT,
    StockMovementType.ADJUSTMENT_OUT,
    StockMovementType.SALES_ISSUE,
    StockMovementType.PRODUCTION_ISSUE,
]

CLASS_A, CLASS_B, CLASS_C = 'A — top 80% of value', 'B — next 15%', 'C — last 5%'

#: Charting every item makes a Pareto unreadable; the curve is drawn over the
#: items that actually carry the value.
PARETO_ITEMS = 15

SHARE_FORMULA = ('=IF(SUM({@consumption_value})=0,0,'
                 '{consumption_value}/SUM({@consumption_value})*100)')
# INDEX(range,1) is the range's first cell, so this is "everything down to me"
# over the whole column — a running cumulative that survives a re-sort.
CUMULATIVE_FORMULA = ('=IF(SUM({@consumption_value})=0,0,'
                      'SUM(INDEX({@consumption_value},1):{consumption_value})'
                      '/SUM({@consumption_value})*100)')

DETAIL_COLUMNS = [
    column('rank', 'Rank', FMT_INT, width=0.6),
    column('item_name', 'Item', width=2.2, excel_width=32),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('category', 'Category', width=1.5, excel_width=24),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('consumption_qty', 'Consumption Qty', FMT_NUMBER, width=1.2),
    column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.4),
    column('share_pct', '% of Total', FMT_PERCENT, width=0.9, formula=SHARE_FORMULA),
    column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0,
           formula=CUMULATIVE_FORMULA),
    column('abc_class', 'Class', width=1.6, align='center', excel_width=24),
    column('on_hand_qty', 'On Hand Qty', FMT_NUMBER, width=1.1),
    column('on_hand_value', 'On Hand Value', FMT_MONEY, width=1.2),
]


class ABCAnalysisReport(BaseInventoryReport):

    REPORT_NAME = 'ABC Analysis'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'ABC Analysis'

    def _consumption(self, params, company, date_from, date_to):
        queryset = (InventoryStockLedger.objects
                    .filter(company=company, is_reversal=False,
                            movement_type__in=CONSUMPTION_TYPES,
                            date__gte=date_from, date__lte=date_to))
        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))

        rows = list(queryset.values('item_id')
                    .annotate(item_name=F('item__name'), sku=F('item__sku'),
                              category=F('item__sub_category__category__name'),
                              uom=F('item__base_uom__symbol'),
                              consumption_qty=Coalesce(Sum('quantity_out'), Value(ZERO)),
                              consumption_value=Coalesce(Sum('total_cost'), Value(ZERO)))
                    .order_by('-consumption_value'))
        return rows, warehouse, category

    @staticmethod
    def _on_hand(company, item_ids, warehouse):
        """Current Available position per item, so class-A items show their cover."""
        if not item_ids:
            return {}
        queryset = WarehouseStockBalance.objects.filter(
            company=company, stock_status=StockStatus.AVAILABLE, item_id__in=item_ids)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        return {
            row['item_id']: (to_decimal(row['quantity']), to_decimal(row['value']))
            for row in queryset.values('item_id').annotate(
                quantity=Coalesce(Sum('quantity'), Value(ZERO)),
                value=Coalesce(Sum('total_value'), Value(ZERO)))
        }

    def _rows(self, consumption, on_hand):
        total = sum((to_decimal(row['consumption_value']) for row in consumption), ZERO)
        rows = []
        cumulative = ZERO
        for rank, row in enumerate(consumption, start=1):
            value = to_decimal(row['consumption_value'])
            cumulative += value
            cumulative_pct = float(cumulative / total * 100) if total else 0.0
            quantity, held_value = on_hand.get(row['item_id'], (ZERO, ZERO))
            rows.append({
                'rank': rank,
                'item_name': row['item_name'],
                'sku': row['sku'],
                'category': row['category'] or '—',
                'uom': row['uom'] or '',
                'consumption_qty': to_decimal(row['consumption_qty']),
                'consumption_value': value,
                'share_pct': float(value / total * 100) if total else 0.0,
                'cumulative_pct': cumulative_pct,
                'abc_class': (CLASS_A if cumulative_pct <= 80
                              else CLASS_B if cumulative_pct <= 95 else CLASS_C),
                'on_hand_qty': quantity,
                'on_hand_value': held_value,
            })
        return rows, total

    @staticmethod
    def _by_class(rows):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row['abc_class'], {
                'abc_class': row['abc_class'], 'items': 0,
                'consumption_value': ZERO, 'on_hand_value': ZERO})
            entry['items'] += 1
            entry['consumption_value'] += to_decimal(row['consumption_value'])
            entry['on_hand_value'] += to_decimal(row['on_hand_value'])
        return [buckets[label] for label in (CLASS_A, CLASS_B, CLASS_C) if label in buckets]

    @staticmethod
    def _by_category(rows):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row['category'], {
                'category': row['category'], 'items': 0,
                'consumption_value': ZERO, 'on_hand_value': ZERO})
            entry['items'] += 1
            entry['consumption_value'] += to_decimal(row['consumption_value'])
            entry['on_hand_value'] += to_decimal(row['on_hand_value'])
        return sorted(buckets.values(),
                      key=lambda entry: entry['consumption_value'], reverse=True)

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=365)
        consumption, warehouse, category = self._consumption(
            params, company, date_from, date_to)
        on_hand = self._on_hand(company, [row['item_id'] for row in consumption], warehouse)
        rows, total_value = self._rows(consumption, on_hand)

        by_class = {entry['abc_class']: entry for entry in self._by_class(rows)}

        def class_count(label):
            return by_class.get(label, {}).get('items', 0)

        a_items = class_count(CLASS_A)
        a_share = (float(to_decimal(by_class.get(CLASS_A, {}).get('consumption_value', ZERO))
                         / total_value * 100) if total_value else 0.0)
        item_share = float(a_items / len(rows) * 100) if rows else 0.0

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'items_consumed': fmt_int(len(rows)),
            'total_consumption_value': fmt_number(total_value),
            'class_a_concentration': (f'{item_share:,.1f}% of items carry '
                                      f'{a_share:,.1f}% of consumption value'),
            'classification_basis': 'Cumulative consumption value (A ≤ 80%, B ≤ 95%, C rest)',
        }

        sections = [
            cards_section([
                card('Items Consumed', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Class A Items', fmt_int(a_items), color='danger', fmt=FMT_INT),
                card('Class B Items', fmt_int(class_count(CLASS_B)),
                     color='warning', fmt=FMT_INT),
                card('Total Consumption Value', fmt_number(total_value),
                     color='success', excel_sum='consumption_value'),
            ], header='Consumption Concentration'),
            info_section(info),
            breakdown_section(
                header='Value Concentration by Class',
                rows=self._by_class(rows),
                columns=[
                    column('abc_class', 'Class', width=1.8, excel_width=28),
                    column('items', 'Items', FMT_INT, width=0.8,
                           excel_agg=countif('abc_class', 'abc_class')),
                    column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.4,
                           excel_agg=sumif('abc_class', 'abc_class', 'consumption_value')),
                    column('on_hand_value', 'On Hand Value', FMT_MONEY, width=1.3,
                           excel_agg=sumif('abc_class', 'abc_class', 'on_hand_value')),
                ],
                chart=chart('donut', 'abc_class', 'consumption_value',
                            title='Consumption Value by Class'),
                share_column='consumption_value',
                totals={'consumption_value': 'sum', 'on_hand_value': 'sum'},
            ),
            breakdown_section(
                header=f'Pareto Curve — Top {PARETO_ITEMS} Items by Consumption Value',
                rows=rows[:PARETO_ITEMS],
                columns=[
                    column('item_name', 'Item', width=2.2, excel_width=32),
                    column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.4),
                    column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0),
                    column('abc_class', 'Class', width=1.6, align='center', excel_width=24),
                ],
                chart=chart('pareto', 'item_name', 'consumption_value',
                            title='Consumption Pareto'),
                totals={'consumption_value': 'sum'},
                empty_text='Nothing was consumed in the selected period.',
            ),
            breakdown_section(
                header='Consumption by Item Category',
                rows=self._by_category(rows),
                columns=[
                    column('category', 'Category', width=1.9, excel_width=30),
                    column('items', 'Items', FMT_INT, width=0.8,
                           excel_agg=countif('category', 'category')),
                    column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.4,
                           excel_agg=sumif('category', 'category', 'consumption_value')),
                    column('on_hand_value', 'On Hand Value', FMT_MONEY, width=1.3,
                           excel_agg=sumif('category', 'category', 'on_hand_value')),
                ],
                chart=chart('bar', 'category', 'consumption_value',
                            title='Consumption Value by Category'),
                share_column='consumption_value',
                totals={'consumption_value': 'sum', 'on_hand_value': 'sum'},
            ),
            table_section(
                header='ABC Ranking — Detail (highest consumption value first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'consumption_qty': 'sum', 'consumption_value': 'sum',
                        'on_hand_qty': 'sum', 'on_hand_value': 'sum'},
                serial=False,          # Rank is the serial here
                empty_text='No consumption was recorded in the selected period.',
            ),
            note_section(
                'Items are ranked by what they consumed over the period and classified on the '
                'cumulative share of that value: A up to 80%, B up to 95%, C the remainder. Class '
                'A deserves tight control — frequent counts, short reorder cycles, negotiated '
                'contracts — while class C is normally best managed with larger, less frequent '
                'orders. Classification is on consumption, not on stock held, because an expensive '
                'item that never moves is a dead-stock problem rather than a high-value flow; the '
                'On Hand columns are shown alongside precisely so that mismatch is visible. '
                'Value-only write-downs are excluded, since a revaluation is not consumption.',
                header='How the classes are assigned and what to do with them',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
