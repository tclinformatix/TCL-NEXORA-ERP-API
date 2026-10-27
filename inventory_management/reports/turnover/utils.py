"""
D2 — Inventory Turnover & Days-on-Hand.

Answers *"how fast is stock cycling, and how long would it last?"*

    Average Inventory = (Opening Value + Closing Value) / 2
    Turnover          = Consumption Value / Average Inventory      (times, per period)
    Days on Hand      = Average Inventory / Consumption Value × days in period

Two deliberate choices make the figures comparable rather than merely arithmetic.
Turnover is also stated **annualised**, because a ratio computed over 30 days and
one computed over a year are not the same number and putting them side by side
without saying so is how turnover reports mislead. And the movement rating is
driven by days-on-hand rather than by the ratio, because days-on-hand is the form
a store keeper can act on: "this much cover left at the current rate".

Opening and closing values are derived from the immutable ledger — the same
signed-movement rules the Stock Summary uses — so the closing value here ties to
that report for the same period.
"""

from decimal import Decimal

from django.db.models import F, Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)
from ..stock_summary.movement_groups import signed_value

# Same movements the ABC analysis and the module dashboard treat as consumption.
CONSUMPTION_TYPES = [
    StockMovementType.MATERIAL_ISSUE_OUT,
    StockMovementType.ADJUSTMENT_OUT,
    StockMovementType.SALES_ISSUE,
    StockMovementType.PRODUCTION_ISSUE,
]

DAYS_IN_YEAR = Decimal('365')

# (rating, inclusive upper bound on days of cover)
RATINGS = [
    ('Fast (under 30 days cover)', 30),
    ('Moderate (30 – 90 days)', 90),
    ('Slow (90 – 180 days)', 180),
    ('Stagnant (over 180 days or no consumption)', None),
]

AVERAGE_FORMULA = '=({opening_value}+{closing_value})/2'
TURNOVER_FORMULA = '=IF({average_inventory}=0,0,{consumption_value}/{average_inventory})'

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.1, excel_width=32),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('category', 'Category', width=1.4, excel_width=22),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('opening_value', 'Opening Value', FMT_MONEY, width=1.2),
    column('closing_value', 'Closing Value', FMT_MONEY, width=1.2),
    column('average_inventory', 'Average Inventory', FMT_MONEY, width=1.3,
           formula=AVERAGE_FORMULA),
    column('consumption_qty', 'Consumption Qty', FMT_NUMBER, width=1.2),
    column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.3),
    column('turnover', 'Turnover (period)', FMT_NUMBER, width=1.1,
           formula=TURNOVER_FORMULA),
    column('turnover_annual', 'Turnover (annualised)', FMT_NUMBER, width=1.2),
    column('days_on_hand', 'Days on Hand', FMT_INT, width=1.0),
    column('rating', 'Movement Rating', width=2.0, align='center', excel_width=32),
]


def rate(days_on_hand, consumption_value):
    if consumption_value <= ZERO:
        return RATINGS[-1][0]
    for label, upper in RATINGS:
        if upper is None or days_on_hand <= upper:
            return label
    return RATINGS[-1][0]


class TurnoverReport(BaseInventoryReport):

    REPORT_NAME = 'Inventory Turnover and Days on Hand'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Turnover'

    def _base_queryset(self, params, company):
        queryset = InventoryStockLedger.objects.filter(company=company)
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
        return queryset, warehouse, category

    @staticmethod
    def _value_at(queryset, item_meta):
        """
        Net value per item from a slice of the ledger, using the same signed
        movement rules as the Stock Summary so the two agree.
        """
        values = {}
        for row in (queryset.values('item_id', 'movement_type')
                    .annotate(item_name=F('item__name'), sku=F('item__sku'),
                              category=F('item__sub_category__category__name'),
                              uom=F('item__base_uom__symbol'),
                              total_cost=Coalesce(Sum('total_cost'), Value(ZERO)))):
            values[row['item_id']] = values.get(row['item_id'], ZERO) + to_decimal(
                signed_value(row))
            item_meta.setdefault(row['item_id'], {
                'item_name': row['item_name'], 'sku': row['sku'],
                'category': row['category'] or '—', 'uom': row['uom'] or ''})
        return values

    def _rows(self, queryset, date_from, date_to, period_days):
        item_meta = {}
        opening = self._value_at(queryset.filter(date__lt=date_from), item_meta)
        closing_movement = self._value_at(
            queryset.filter(date__lte=date_to), item_meta)

        consumption = {}
        for row in (queryset.filter(is_reversal=False,
                                    movement_type__in=CONSUMPTION_TYPES,
                                    date__gte=date_from, date__lte=date_to)
                    .values('item_id')
                    .annotate(item_name=F('item__name'), sku=F('item__sku'),
                              category=F('item__sub_category__category__name'),
                              uom=F('item__base_uom__symbol'),
                              quantity=Coalesce(Sum('quantity_out'), Value(ZERO)),
                              value=Coalesce(Sum('total_cost'), Value(ZERO)))):
            consumption[row['item_id']] = (to_decimal(row['quantity']),
                                           to_decimal(row['value']))
            item_meta.setdefault(row['item_id'], {
                'item_name': row['item_name'], 'sku': row['sku'],
                'category': row['category'] or '—', 'uom': row['uom'] or ''})

        period = Decimal(period_days or 1)
        rows = []
        for item_id, meta in item_meta.items():
            opening_value = opening.get(item_id, ZERO)
            closing_value = closing_movement.get(item_id, ZERO)
            average = (opening_value + closing_value) / 2
            quantity, value = consumption.get(item_id, (ZERO, ZERO))

            turnover = (value / average) if average > ZERO else ZERO
            # Cover only means something when stock is actually being consumed.
            days = int(average / value * period) if value > ZERO else 0
            rows.append({
                **meta,
                'opening_value': opening_value,
                'closing_value': closing_value,
                'average_inventory': average,
                'consumption_qty': quantity,
                'consumption_value': value,
                'turnover': turnover,
                'turnover_annual': (turnover * DAYS_IN_YEAR / period) if period else ZERO,
                'days_on_hand': days,
                'rating': rate(days, value),
            })
        rows.sort(key=lambda row: to_decimal(row['consumption_value']), reverse=True)
        return rows

    @staticmethod
    def _roll_up(rows, key, order=None):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'items': 0, 'average_inventory': ZERO,
                'consumption_value': ZERO})
            entry['items'] += 1
            entry['average_inventory'] += to_decimal(row['average_inventory'])
            entry['consumption_value'] += to_decimal(row['consumption_value'])
        # Rolled-up turnover is recomputed from the summed values, never averaged
        # from the item ratios — averaging ratios is not a ratio of the totals.
        for entry in buckets.values():
            average = entry['average_inventory']
            entry['turnover'] = (entry['consumption_value'] / average
                                 if average > ZERO else ZERO)
        if order:
            return [buckets[label] for label in order if label in buckets]
        return sorted(buckets.values(),
                      key=lambda entry: entry['consumption_value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind, order=None):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key, order),
            columns=[
                column(key, label, width=2.0, excel_width=32),
                column('items', 'Items', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('average_inventory', 'Average Inventory', FMT_MONEY, width=1.3,
                       excel_agg=sumif(key, key, 'average_inventory')),
                column('consumption_value', 'Consumption Value', FMT_MONEY, width=1.3,
                       excel_agg=sumif(key, key, 'consumption_value')),
                column('turnover', 'Turnover', FMT_NUMBER, width=1.0,
                       formula='=IF({average_inventory}=0,0,'
                               '{consumption_value}/{average_inventory})'),
            ],
            chart=chart(chart_kind, key, 'consumption_value', title=header),
            totals={'average_inventory': 'sum', 'consumption_value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=365)
        period_days = (date_to - date_from).days + 1
        queryset, warehouse, category = self._base_queryset(params, company)
        rows = self._rows(queryset, date_from, date_to, period_days)

        average_total = sum((to_decimal(row['average_inventory']) for row in rows), ZERO)
        consumption_total = sum((to_decimal(row['consumption_value']) for row in rows), ZERO)
        closing_total = sum((to_decimal(row['closing_value']) for row in rows), ZERO)
        company_turnover = (consumption_total / average_total) if average_total > ZERO else ZERO
        annualised = (company_turnover * DAYS_IN_YEAR / Decimal(period_days)
                      if period_days else ZERO)
        company_days = (int(average_total / consumption_total * Decimal(period_days))
                        if consumption_total > ZERO else 0)
        stagnant = sum(1 for row in rows if row['rating'] == RATINGS[-1][0])

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({period_days} days)',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'items_analysed': fmt_int(len(rows)),
            'stagnant_items': fmt_int(stagnant),
            'closing_inventory_value': fmt_number(closing_total),
            'basis': 'Average inventory = (opening + closing) / 2, from the stock ledger',
        }

        sections = [
            cards_section([
                card('Turnover (period)', f'{company_turnover:,.2f}x', color='primary'),
                card('Turnover (annualised)', f'{annualised:,.2f}x', color='info'),
                card('Days on Hand', fmt_int(company_days), color='warning', fmt=FMT_INT),
                card('Consumption Value', fmt_number(consumption_total),
                     color='success', excel_sum='consumption_value'),
            ], header='How Fast Inventory is Cycling'),
            info_section(info),
            self._breakdown(rows, 'Turnover by Movement Rating', 'rating', 'Rating', 'donut',
                            order=[label for label, _ in RATINGS]),
            self._breakdown(rows, 'Turnover by Item Category', 'category', 'Category', 'bar'),
            table_section(
                header='Turnover by Item — Detail (highest consumption value first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'opening_value': 'sum', 'closing_value': 'sum',
                        'average_inventory': 'sum', 'consumption_qty': 'sum',
                        'consumption_value': 'sum'},
                empty_text='No stock movement in the selected period.',
            ),
            note_section(
                'Turnover is consumption value over average inventory, where average inventory is '
                'the mean of the opening and closing values taken from the stock ledger. The '
                'period ratio and the annualised ratio are both shown because a ratio computed '
                f'over {period_days} days is not comparable with one computed over a year, and '
                'reporting only the raw figure is how turnover reports mislead. Days on Hand is '
                'the same relationship expressed as cover — how long the average holding would '
                'last at the period\'s consumption rate — and it is what the movement rating is '
                'based on, because cover is the form a store keeper can act on. An item with no '
                'consumption has no meaningful turnover and is rated Stagnant rather than shown '
                'as zero-days cover; those items are the working capital to attack first. Rolled-'
                'up turnover is recomputed from summed values, not averaged from item ratios.',
                header='How turnover and cover are calculated',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
