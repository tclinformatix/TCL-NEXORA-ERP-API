"""
What moved over the period: received, consumed, how fast stock turns, what is
issued most, which consumed items are about to run out, and where consumption
went.

## Turnover is the Turnover report's arithmetic

    Average Inventory = (Opening Value + Closing Value) / 2
    Turnover          = Consumption Value / Average Inventory
    Days on Hand      = Average Inventory / Consumption Value x days in period

`reports.turnover` computes that per item in Python and rolls it up by
recomputing the ratio from summed values. The company figure here is the same
roll-up -- a ratio of totals, never an average of ratios -- with the opening and
closing values taken inside one aggregate from the signed-value expression that
`base` derives from the same movement table. `CONSUMPTION_TYPES`, `DAYS_IN_YEAR`
and `rate()` are imported from the report, not restated.

## Cover works without minimum levels

Nobody on this deployment has set a minimum stock level, so "below minimum"
cannot run. Days of cover can: available stock divided by the item's own
average daily consumption over the period. An item consumed at 5 a day with 10
available has two days left, whatever its minimum would have been.

## Consumption by destination is the Consumption report's filter

Approved, unreversed issues dated in the period -- `reports.consumption`'s
queryset, grouped by project (or cost centre where there is no project).
"""

from datetime import date
from decimal import Decimal

from django.db.models import Count, F, Q
from django.db.models.functions import TruncMonth

from inventory_management.material_issue.models import MaterialIssueLineItem, MaterialIssueStatus
from inventory_management.reports.stock_summary.movement_groups import (
    RECEIPTS, TRANSFER_IN, TRANSFER_OUT,
)
from inventory_management.reports.turnover.utils import CONSUMPTION_TYPES, DAYS_IN_YEAR, rate
from inventory_management.stock_management.models import StockStatus

from analytics.core.cache import DOMAIN_INVENTORY, TTL_SERIES
from analytics.core.provider import AIMetric, register

from .base import (
    STOCKOUT_COVER_DAYS, TOP_ISSUED, TOP_N, ZERO, InventoryBase,
    group_value_expression, money, qty, signed_value_expression, total,
)

FEATURE = 'stock-analytics'


def _ratio(numerator, denominator, places='0.01'):
    if not denominator or denominator <= 0:
        return None
    return str((Decimal(numerator) / Decimal(denominator)).quantize(Decimal(places)))


def _months(start, end):
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        yield cursor
        cursor = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)


@register
class MovementFlow(InventoryBase):

    key = 'inventory.flow'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_INVENTORY,)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'What moved in stock over the period: received, consumed, turnover '
        'and days on hand, and the items issued most, for the caller\'s '
        'warehouses.'
    )
    ai_metrics = (
        AIMetric('received', unit='currency'),
        AIMetric('consumed', unit='currency'),
        AIMetric('movements', unit='count'),
        AIMetric('turnover_annualised', unit='ratio'),
        AIMetric('days_on_hand', unit='days'),
    )
    ai_list_field = 'top_issued'

    def _consuming(self, start, end):
        return Q(is_reversal=False, movement_type__in=CONSUMPTION_TYPES,
                 date__gte=start, date__lte=end)

    # ------------------------------------------------------------------
    # build: one period

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False})

        start, end = self.window()
        days = (end - start).days + 1
        ledger = self.ledger()
        in_window = Q(date__gte=start, date__lte=end)
        consuming = self._consuming(start, end)

        totals = ledger.aggregate(
            opening=total(signed_value_expression(), filter=Q(date__lt=start)),
            closing=total(signed_value_expression(), filter=Q(date__lte=end)),
            consumption=total('total_cost', filter=consuming),
            received=total(group_value_expression(RECEIPTS), filter=in_window),
            transfers_in=total(group_value_expression(TRANSFER_IN), filter=in_window),
            transfers_out=total(group_value_expression(TRANSFER_OUT), filter=in_window),
            movements=Count('id', filter=in_window),
        )

        average = (totals['opening'] + totals['closing']) / 2
        consumption = totals['consumption']
        turnover = (consumption / average) if average > ZERO else ZERO
        days_on_hand = int(average / consumption * days) if consumption > ZERO else 0

        consumed = list(
            ledger.filter(consuming)
            .values('item_id', 'item__name', 'item__sku', 'item__base_uom__symbol')
            .annotate(quantity=total('quantity_out'), value=total('total_cost'))
            .order_by('-value'))

        return self._envelope({
            'has_scope': True,
            'period': {'from': start.isoformat(), 'to': end.isoformat(), 'days': days},
            'totals': {
                'opening_value': money(totals['opening']),
                'closing_value': money(totals['closing']),
                'average_inventory': money(average),
                'received': money(totals['received']),
                'consumed': money(consumption),
                'transfers_in': money(totals['transfers_in']),
                'transfers_out': money(totals['transfers_out']),
                'movements': totals['movements'],
            },
            'turnover': {
                'period': _ratio(consumption, average) if average > ZERO else None,
                'annualised': (str((turnover * DAYS_IN_YEAR / days).quantize(Decimal('0.01')))
                               if average > ZERO else None),
                'days_on_hand': days_on_hand if consumption > ZERO else None,
                'rating': rate(days_on_hand, consumption),
            },
            'top_issued': [self._issued_row(row) for row in consumed[:TOP_ISSUED]],
            'consumed_items': len(consumed),
            'cover': self._cover(consumed, days),
            'destinations': self._destinations(company_ids, start, end),
        })

    @staticmethod
    def _issued_row(row):
        return {
            'item_id': str(row['item_id']),
            'name': row['item__name'],
            'sku': row['item__sku'],
            'uom': row['item__base_uom__symbol'] or '',
            'quantity': qty(row['quantity']),
            'value': money(row['value']),
        }

    def _cover(self, consumed, days):
        """
        Days of cover for every consumed item, lowest first.

        One balance query for all of them, keyed by a subquery of the consumed
        items rather than an IN list of their ids.
        """
        rates = {row['item_id']: row for row in consumed if row['quantity'] > ZERO}
        if not rates:
            return {'at_risk': 0, 'threshold_days': STOCKOUT_COVER_DAYS, 'rows': []}

        available = {
            row['item_id']: row['available'] for row in
            self.balances()
            .filter(stock_status=StockStatus.AVAILABLE, item_id__in=list(rates))
            .values('item_id')
            .annotate(available=total(F('quantity') - F('reserved_quantity')))
            .order_by()
        }

        rows = []
        for item_id, row in rates.items():
            daily = row['quantity'] / days
            on_hand = max(available.get(item_id, ZERO), ZERO)
            cover = on_hand / daily if daily > ZERO else None
            rows.append((cover, row, on_hand))
        rows.sort(key=lambda entry: (entry[0] is None, entry[0] or ZERO))

        return {
            'at_risk': sum(1 for cover, _, _ in rows
                           if cover is not None and cover < STOCKOUT_COVER_DAYS),
            'threshold_days': STOCKOUT_COVER_DAYS,
            'rows': [{
                **self._issued_row(row),
                'available': qty(on_hand),
                'daily_use': qty(row['quantity'] / days),
                'cover_days': None if cover is None else int(cover),
            } for cover, row, on_hand in rows[:TOP_N]],
        }

    def _destinations(self, company_ids, start, end):
        lines = self.narrow(
            MaterialIssueLineItem.objects.filter(
                material_issue__company_id__in=company_ids,
                material_issue__status=MaterialIssueStatus.APPROVED,
                material_issue__is_reversed=False,
                material_issue__issue_date__gte=start,
                material_issue__issue_date__lte=end),
            'material_issue__warehouse')

        grand = lines.aggregate(value=total('total_cost'))['value']
        rows = (lines.values('material_issue__project_id',
                             'material_issue__project__project_name',
                             'material_issue__cost_center_id',
                             'material_issue__cost_center__cost_center_name')
                .annotate(value=total('total_cost'),
                          issues=Count('material_issue', distinct=True))
                .order_by('-value')[:TOP_N])
        return {
            'total': money(grand),
            'rows': [{
                'project': row['material_issue__project_id'] or None,
                'cost_center': (str(row['material_issue__cost_center_id'])
                                if row['material_issue__cost_center_id'] else None),
                'label': (row['material_issue__project__project_name']
                          or row['material_issue__cost_center__cost_center_name']
                          or 'Unassigned'),
                'value': money(row['value']),
                'issues': row['issues'],
            } for row in rows],
        }

    # ------------------------------------------------------------------
    # series: the trend window, one row per month

    def series(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'buckets': []})

        start, end = self.window()
        in_window = Q(date__gte=start, date__lte=end)
        consuming = Q(is_reversal=False, movement_type__in=CONSUMPTION_TYPES)
        rows = {
            row['month']: row for row in
            self.ledger().filter(in_window)
            .annotate(month=TruncMonth('date'))
            .values('month')
            .annotate(
                received=total(group_value_expression(RECEIPTS)),
                consumed=total('total_cost', filter=consuming),
                transfers_in=total(group_value_expression(TRANSFER_IN)),
                transfers_out=total(group_value_expression(TRANSFER_OUT)),
            )
            .order_by('month')
        }

        def month_key(value):
            return value.date() if hasattr(value, 'date') else value

        rows = {month_key(key): value for key, value in rows.items() if key is not None}
        buckets = []
        for month in _months(start, end):
            row = rows.get(month, {})
            buckets.append({
                'month': month.isoformat(),
                'received': money(row.get('received')),
                'consumed': money(row.get('consumed')),
                'transfers_in': money(row.get('transfers_in')),
                'transfers_out': money(row.get('transfers_out')),
            })

        return self._envelope({
            'has_scope': True,
            'buckets': buckets,
            'basis': ('Received is every receipt net of reversals; consumed is issues and '
                      'write-offs, as the Turnover report counts consumption.'),
        })


@register
class MovementSeries(MovementFlow):
    """`inventory.series` -- `MovementFlow.series()`, registered under its own key.

    Same class, same scope and cache policy; `build()` here is the only
    difference, since `AnalyticsProvider`/`InventoryBase.run()` always calls
    `build()`, not a widget-specific method name.
    """

    key = 'inventory.series'

    # A pure monthly trend (`buckets` only) -- overridden, not inherited from
    # `MovementFlow`, since that ai_summary/ai_metrics/ai_list_field describe
    # fields (`top_issued`, `turnover`) this build() never returns.
    ai_summary = (
        'The monthly stock movement trend -- received, consumed and '
        'transfers, oldest month first -- for the caller\'s warehouses.'
    )
    ai_metrics = ()
    ai_list_field = None

    def build(self):
        return self.series()
