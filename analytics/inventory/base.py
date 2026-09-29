"""
What every inventory analytics module shares: scope, window, envelope, and the
two ledger value expressions.

The twin of `analytics.procurement.base`. `service.py` (the attention list)
predates it and keeps its own helpers; the four modules added with the
dashboard redesign -- `summary`, `flow`, `inbound`, `work` -- read through here
so they share one warehouse scope and one money rounding.

## Scope is company AND location

Every stock figure is narrowed through `WarehouseScope`: the caller's
companies, then only the warehouses whose project sits in a granted location,
plus project-less stores the company owns. See `warehouse_scope` for why the
second half exists. A `warehouse` filter narrows further and is never a way out
of the scope -- a foreign id simply matches no row.

## Nothing here restates a movement rule

`signed_value_expression` and `group_value_expression` are generated from
`reports.stock_summary.movement_groups` -- the same table the Stock Summary and
Turnover reports read row by row in Python. The dashboard needs the same
arithmetic inside one aggregate instead of over every ledger row, so the SQL
is derived from that table rather than re-listed, and a test asserts the two
agree for every movement type.
## Provider registry, on top of a pre-existing envelope

This module (and `service.py`) predates `analytics.core.provider` and already
had its own scope, caching and envelope before that base class existed. Rather
than rewrite every `build()`/`attention()`/`summary()` method to the newer
`(data, source, computed_at)` contract, `InventoryBase` subclasses
`AnalyticsProvider` for the registry/`is_permitted()`/`cache_key()` machinery
only, and overrides `run()` to cache and return the FULL envelope each method
already produces via `self._envelope(...)` -- exactly what the old
`InventoryAnalyticsViewSet._serve` did by hand. `_envelope`'s one-argument
shape is therefore unchanged, and no business method in this package moved.
"""

from decimal import Decimal

from django.db.models import Case, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from inventory_management.reports.stock_summary.movement_groups import MOVEMENT_GROUPS
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)
from inventory_management.warehouse_management.utils.warehouse_scope import WarehouseScope

from analytics.core import cache as analytics_cache
from analytics.core.provider import AnalyticsProvider

SERVICE = 'erp'
ZERO = Decimal('0')

#: Rows per ranked list. The full list is the report behind the same filters.
TOP_N = 8

#: The "most issued" chart, as in the reference design's top-ten bar.
TOP_ISSUED = 10

#: Days of cover under which consumed stock counts as a stock-out risk. A week
#: is the shortest lead time a store can plausibly act on; it is reported as the
#: threshold it is, not dressed up as a configured policy -- there is none.
STOCKOUT_COVER_DAYS = 7

#: Stock held back from use (quality state, not movement).
HELD_STATUSES = (StockStatus.QUARANTINE, StockStatus.REJECTED)

MONEY_FIELD = DecimalField(max_digits=20, decimal_places=3)


def money(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def qty(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.001')))


def total(expression, **extra):
    return Coalesce(Sum(expression, **extra), Value(ZERO), output_field=MONEY_FIELD)


def signed_value_expression():
    """
    `movement_groups.signed_value` as a SQL expression.

    Direction comes from which quantity column is populated, and
    VALUE_ADJUSTMENT_OUT -- value with no quantity -- reads as an outflow.
    """
    cost = Coalesce(F('total_cost'), Value(ZERO), output_field=MONEY_FIELD)
    return Case(
        When(quantity_in__gt=0, then=cost),
        When(quantity_out__gt=0, then=-cost),
        When(movement_type=StockMovementType.VALUE_ADJUSTMENT_OUT, then=-cost),
        default=Value(ZERO),
        output_field=MONEY_FIELD,
    )


def group_value_expression(group):
    """
    The net value of one movement group (receipts, issues, ...), reversals folded
    in with their sign -- a cancelled receipt reduces receipts, as on the Stock
    Summary report.
    """
    cost = Coalesce(F('total_cost'), Value(ZERO), output_field=MONEY_FIELD)
    whens = [
        When(movement_type=movement_type, then=cost if sign > 0 else -cost)
        for movement_type, (movement_group, sign) in MOVEMENT_GROUPS.items()
        if movement_group == group
    ]
    return Case(*whens, default=Value(ZERO), output_field=MONEY_FIELD)


def days_since(moment, today):
    """Whole days from a datetime or date to `today`, or `None`."""
    if moment is None:
        return None
    day = moment.date() if hasattr(moment, 'date') else moment
    return max((today - day).days, 0)


class InventoryBase(AnalyticsProvider):
    """Scope, window and envelope, for the caller's companies and locations."""

    def __init__(self, context):
        super().__init__(context)
        self._scope = None

    def company_ids(self):
        return list(self.context.scoped_company_ids)

    def today(self):
        return self.context.as_of or timezone.now().date()

    @property
    def scope(self):
        if self._scope is None:
            self._scope = WarehouseScope.for_context(self.context)
        return self._scope

    def narrow(self, queryset, *paths):
        """
        Keep rows whose warehouse (at any of `paths`) is visible, and -- when the
        caller picked one -- is that warehouse.
        """
        paths = paths or ('warehouse',)
        queryset = self.scope.narrow(queryset, *paths)
        warehouse_id = self.context.warehouse_id
        if warehouse_id:
            chosen = Q()
            for path in paths:
                chosen |= Q(**{f'{path}_id': warehouse_id})
            queryset = queryset.filter(chosen)
        return queryset

    def balances(self):
        return self.narrow(
            WarehouseStockBalance.objects.filter(company_id__in=self.company_ids()))

    def ledger(self):
        return self.narrow(
            InventoryStockLedger.objects.filter(company_id__in=self.company_ids()))

    def window(self):
        """(start, end), resolved the way every analytics widget resolves it."""
        return self.context.resolved_range()

    def _envelope(self, data):
        now = timezone.now()
        return {
            'service': SERVICE,
            'generated_at': now.isoformat(),
            'is_stale': False,
            'data': {**data, 'computed_at': now.isoformat()},
        }

    def cache_extra(self):
        """
        Inputs outside `cache.key_for`'s standard key that change the answer.

        The warehouse filter and the location grant: two callers with the same
        company but different locations must never share an entry.
        """
        return {
            'wh': self.context.warehouse_id or 'all',
            'loc': self.scope.fingerprint(),
        }

    def run(self):
        """
        Cache and permission-wrap around a `build()`/`attention()`/`summary()`
        that already returns its own full envelope via `self._envelope(...)`
        (see the module docstring) -- so this caches and returns that envelope
        whole, exactly as the pre-registry view code did, rather than the
        newer `AnalyticsProvider.run()`'s raw-data contract.
        """
        cacheable = self.cache_ttl is not None
        key = self.cache_key() if cacheable else None

        if cacheable and not self.context.refresh:
            cached = analytics_cache.get(key)
            if cached is not None:
                return {**cached, 'cache': 'hit'}

        payload = self.build()
        if cacheable:
            analytics_cache.set(key, payload, self.cache_ttl)
        return {**payload, 'cache': 'miss'}
