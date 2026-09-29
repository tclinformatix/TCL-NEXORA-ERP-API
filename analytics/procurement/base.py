"""
What every procurement analytics module shares: scope, window, envelope, and the
three money expressions.

Split out of `service.py` when the tab grew from one service to four
(`service`, `prices`, `payables`, `work`). Nothing here is new -- these are the
helpers `ProcurementService` already had, moved so the other three read the
same scope rule and the same currency normalisation rather than growing their
own copies. See `service.py` for why each of them exists.

## Provider registry

`ProcurementBase` subclasses `analytics.core.provider.AnalyticsProvider` for
the registry/`is_permitted()`/`cache_key()` machinery, but overrides `run()`
to cache and return the full envelope `build()`/`summary()`/`series()`/
`attention()` already produce via `self._envelope(...)` -- see
`analytics.inventory.base`'s twin docstring for the reasoning; it is the same
one here.
"""

from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone

from procurement.purchase_order.models import PurchaseOrderLineItems
from procurement.reports.base.domain import (
    COMMITTED_PO_STATES, line_value_expression, scope_to_companies,
)

from analytics.core import cache as analytics_cache
from analytics.core.provider import AnalyticsProvider

SERVICE = 'erp'
ZERO = Decimal('0.00')

#: How long a document may sit in one stage before it is worth naming. Two
#: weeks is the same threshold the payroll tab uses for a stuck run; there is no
#: configured SLA anywhere in this codebase to read instead, and this is
#: reported as the threshold it is rather than dressed up as a policy.
STALE_DAYS = 14

#: Rows returned per attention group and per ranked list. The full list is the
#: matching report behind the same filters.
TOP_N = 8

MONEY_FIELD = DecimalField(max_digits=20, decimal_places=3)

# The three line-level value expressions the commitment report uses. Imported
# rather than rewritten so the tab and the report cannot drift.
COMMITTED_VALUE = line_value_expression('ordered_quantity')
RECEIVED_VALUE = line_value_expression('received_quantity')
BILLED_VALUE = line_value_expression('billed_quantity')


def money(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def total(expression, **extra):
    return Coalesce(Sum(expression, **extra), Value(Decimal('0')), output_field=MONEY_FIELD)


def open_balance(*pairs):
    """
    `Greatest(sum of (a - b), 0)` -- an open balance that never goes negative.

    The payables report loops in Python and `continue`s past any row whose open
    amount is <= 0. Clamping each row at zero in SQL is the same arithmetic in
    one query instead of one per row, and the parity test asserts it.
    """
    result = None
    for held, *settled_fields in pairs:
        term = Coalesce(F(held), Value(Decimal('0')))
        for settled in settled_fields:          # e.g. payments and supplier credits
            term = term - Coalesce(F(settled), Value(Decimal('0')))
        result = term if result is None else result + term
    return Greatest(result, Value(Decimal('0')), output_field=MONEY_FIELD)


def bill_open_base_expression():
    """
    SQL twin of ``procurement.reports.payables.utils.bill_open_base``: a bill's base total less
    what relieved it (payments, debit notes, advance adjustments — bill currency) at the bill's
    rate, clamped at zero like the report's ``continue``.
    """
    zero = Value(Decimal('0'))
    relieved = (Coalesce(F('settled_amount'), zero) + Coalesce(F('credited_amount'), zero)
                + Coalesce(F('advance_adjusted_amount'), zero))
    rate = Coalesce(F('exchange_rate'), Value(Decimal('1')))
    open_base = ExpressionWrapper(Coalesce(F('total_payable_base'), zero) - relieved * rate,
                                  output_field=MONEY_FIELD)
    return Greatest(open_base, zero, output_field=MONEY_FIELD)


def days_since(moment, today):
    """Whole days from a datetime or date to `today`, or `None`."""
    if moment is None:
        return None
    day = moment.date() if hasattr(moment, 'date') else moment
    return max((today - day).days, 0)


class ProcurementBase(AnalyticsProvider):
    """Scope, window and envelope, for the caller's companies."""

    def run(self):
        """See `analytics.inventory.base.InventoryBase.run` -- same reasoning,
        same shape: cache and return the whole pre-existing envelope."""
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

    def company_ids(self):
        return list(self.context.scoped_company_ids)

    def today(self):
        return self.context.as_of or timezone.now().date()

    def _scope(self, queryset, company_ids):
        """
        Scope by the rule registered for the model in the procurement domain.

        An unregistered model raises rather than returning everything, which is
        the property that makes this safe to call on models whose company route
        is neither obvious nor direct -- the goods receipt, above all.
        """
        return scope_to_companies(queryset, company_ids)

    def _po_lines(self, company_ids, committed_only=True):
        lines = self._scope(PurchaseOrderLineItems.objects.all(), company_ids)
        if committed_only:
            lines = lines.filter(purchase_order__status__in=COMMITTED_PO_STATES)
        return lines

    def _date_bounded(self, queryset, path):
        """
        Apply the tab's date range on `path`.

        The basis is the PO's `created_at`, which is `DEFAULT_PO_DATE_BASIS` in
        the report context -- and the only workable one here, since `approved_at`
        is NULL on every order in this deployment.
        """
        if self.context.date_from is not None:
            queryset = queryset.filter(**{f'{path}__gte': self.context.date_from})
        if self.context.date_to is not None:
            queryset = queryset.filter(**{f'{path}__lte': self.context.date_to})
        return queryset

    def _envelope(self, data):
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            'is_stale': False,
            'data': data,
        }
