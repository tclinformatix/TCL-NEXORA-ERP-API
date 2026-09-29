"""
The stock position, as at now: what is held, where, in what state, and what is
short.

## One aggregate per question

Value, quantity, distinct items and held stock come from ONE aggregate over the
scoped balances (`filter=Q(...)` per figure), not one query each -- the old
company summary ran the value and quantity sums as two separate scans of the
same table. The status split, the category and warehouse rankings are one
grouped query apiece.

## Shortage is the reorder report's rule, in SQL

Available-to-promise (on hand less reserved, AVAILABLE stock only) against the
item's minimum level, and the suggested order is the larger of the shortfall
and the reorder quantity -- `reports.reorder`. The report loops over every item
in Python; here the per-item ATP is a correlated subquery and the counts are
one aggregate, so the cost does not grow with the item master.

When no item has a minimum at all the check reports itself unavailable instead
of a confident zero -- the same honesty `service.InventoryService` shows on the
attention list, and for the same reason: "0 below minimum" would be read as
"well stocked".
"""

from django.db.models import Count, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Greatest

from inventory_management.models import Item
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance
from inventory_management.warehouse_management.models import Warehouse

from analytics.core.cache import DOMAIN_INVENTORY, TTL_TODAY
from analytics.core.provider import AIMetric, register

from .base import HELD_STATUSES, MONEY_FIELD, TOP_N, ZERO, InventoryBase, money, qty, total

FEATURE = 'stock-analytics'

SHORTAGE_UNAVAILABLE = {
    'reason': ('No item has a minimum stock level set, so there is no threshold '
               'to compare available stock against.'),
    'fix': ('Set a minimum stock level (and reorder quantity) on the items that '
            'should be replenished.'),
}


@register
class PositionSummary(InventoryBase):

    key = 'inventory.summary'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_INVENTORY,)
    cache_ttl = TTL_TODAY

    # Metric names are not the literal `position.*` keys -- `position` is a
    # nested object, and a flat AI metric named `value` or `lines` would be
    # ambiguous out of context, the same reasoning `payroll.forecast` used.
    ai_summary = (
        'The stock position right now: total value and quantity on hand, how '
        'many lines are held back (quarantine/rejected), and how many items '
        'are below their minimum, for the caller\'s warehouses.'
    )
    ai_metrics = (
        AIMetric('stock_value', unit='currency', definition_key='inventory.summary.value'),
        AIMetric('stock_quantity', unit='quantity'),
        AIMetric('item_count', unit='count'),
        AIMetric('line_count', unit='count'),
        AIMetric('held_value', unit='currency'),
        AIMetric('held_lines', unit='count'),
    )
    # No single top-level list: `by_category`/`by_warehouse`/`shortage` are
    # each a nested {top: [...]} shape, not a list `ai_access` can truncate
    # directly -- same call `finance.cashflow` made for its own nested shape.

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False})

        balances = self.balances()
        in_stock = Q(quantity__gt=0)
        held = Q(stock_status__in=HELD_STATUSES)

        # Aliases never reuse a field name: `quantity=Sum('quantity')` beside a
        # `filter=Q(quantity__gt=0)` makes the filter read the aggregate.
        totals = balances.aggregate(
            value=total('total_value'),
            in_stock_value=total('total_value', filter=in_stock),
            quantity_total=total('quantity'),
            items=Count('item', distinct=True, filter=in_stock),
            lines=Count('id', filter=in_stock),
            held_value=total('total_value', filter=held),
            held_lines=Count('id', filter=held & in_stock),
        )

        return self._envelope({
            'has_scope': True,
            'as_of': self.today().isoformat(),
            'position': {
                'value': money(totals['value']),
                'quantity': qty(totals['quantity_total']),
                'items': totals['items'],
                'lines': totals['lines'],
                'held_value': money(totals['held_value']),
                'held_lines': totals['held_lines'],
            },
            'warehouses': self._warehouses(),
            'by_status': self._by_status(balances),
            'by_category': self._ranked(
                balances, 'item__sub_category__category_id',
                'item__sub_category__category__name', totals['in_stock_value']),
            'by_warehouse': self._ranked(
                balances, 'warehouse_id', 'warehouse__name', totals['in_stock_value'],
                extra=('warehouse__code',)),
            'shortage': self._shortage(company_ids, balances),
        })

    # ------------------------------------------------------------------

    def _warehouses(self):
        visible = Warehouse.objects.filter(id__in=self.scope.ids())
        if self.context.warehouse_id:
            visible = visible.filter(id=self.context.warehouse_id)
        counts = visible.aggregate(total=Count('id'), active=Count('id', filter=Q(is_active=True)))
        return {'visible': counts['total'], 'active': counts['active']}

    @staticmethod
    def _by_status(balances):
        """Every status, in the model's order -- the chart renders a fixed set."""
        rows = {
            row['stock_status']: row for row in
            balances.values('stock_status').annotate(
                value=total('total_value'), quantity_total=total('quantity'),
                lines=Count('id', filter=Q(quantity__gt=0)),
            ).order_by()
        }
        return [{
            'key': key,
            'label': label,
            'value': money(rows.get(key, {}).get('value')),
            'quantity': qty(rows.get(key, {}).get('quantity_total')),
            'lines': rows.get(key, {}).get('lines', 0),
        } for key, label in StockStatus.choices]

    @staticmethod
    def _ranked(balances, id_path, label_path, grand_total, extra=()):
        """Top N by value among in-stock rows, and everything else as one figure."""
        rows = list(
            balances.filter(quantity__gt=0)
            .values(id_path, label_path, *extra)
            .annotate(value=total('total_value'), items=Count('item', distinct=True))
            .order_by('-value')[:TOP_N])
        shown = sum((row['value'] for row in rows), ZERO)
        return {
            'top': [{
                'id': str(row[id_path] or ''),
                'label': row[label_path] or 'Unassigned',
                'code': row.get(extra[0]) if extra else None,
                'value': money(row['value']),
                'items': row['items'],
            } for row in rows],
            'other': money(max((grand_total or ZERO) - shown, ZERO)),
            'total': money(grand_total),
        }

    def _shortage(self, company_ids, balances):
        with_policy = Item.objects.filter(
            company_id__in=company_ids, is_active=True, is_stock_item=True,
            min_stock_level__gt=0)
        if not with_policy.exists():
            return {'available': False, **SHORTAGE_UNAVAILABLE,
                    'below': None, 'out': None, 'rows': []}

        atp = (balances.filter(stock_status=StockStatus.AVAILABLE, item_id=OuterRef('pk'))
               .order_by()
               .values('item_id')
               .annotate(atp=Sum(F('quantity') - F('reserved_quantity')))
               .values('atp')[:1])
        short = (with_policy
                 .annotate(atp=Coalesce(Subquery(atp, output_field=MONEY_FIELD),
                                        Value(ZERO), output_field=MONEY_FIELD))
                 .annotate(shortfall=Greatest(F('min_stock_level') - F('atp'), Value(ZERO),
                                              output_field=MONEY_FIELD))
                 .filter(shortfall__gt=0))

        counts = short.aggregate(below=Count('id'), out=Count('id', filter=Q(atp__lte=0)))
        rows = (short.order_by('-shortfall', 'name')
                .values('id', 'sku', 'name', 'atp', 'min_stock_level', 'reorder_qty',
                        'shortfall', uom=F('base_uom__symbol'))[:TOP_N])
        return {
            'available': True,
            'below': counts['below'],
            'out': counts['out'],
            'rows': [{
                'item_id': str(row['id']),
                'sku': row['sku'],
                'name': row['name'],
                'uom': row['uom'] or '',
                'available': qty(row['atp']),
                'minimum': qty(row['min_stock_level']),
                'shortfall': qty(row['shortfall']),
                'suggested': qty(max(row['shortfall'], row['reorder_qty'] or ZERO)),
                'out': row['atp'] <= 0,
            } for row in rows],
        }


# Kept importable for the parity test, which checks this module and the report
# read the same balance table.
__all__ = ['PositionSummary', 'SHORTAGE_UNAVAILABLE', 'WarehouseStockBalance']
