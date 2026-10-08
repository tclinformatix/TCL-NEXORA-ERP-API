"""
Which items are getting dearer, and which cheaper.

## The same price the report and the PO screen use

A price here is what `price_trend` and `item_price_history` already call a
price: `unit_price * purchase_order__exchange_rate` on a committed order line,
with zero-priced placeholder lines excluded. Nothing is compared against a
catalogue or capability rate -- that is the price-trend report's job, per item,
and it is linked from the widget rather than approximated here.

## One query

Every item's weighted average in two windows comes back from a single GROUP BY
with filtered sums:

  * **current**  -- the dashboard's period (`date_from`..`date_to`);
  * **baseline** -- the stretch immediately before it, `max(period, 90 days)`
    long, so a one-month period is compared against a quarter of history
    rather than against a month in which the item was probably not bought.

Only items bought in BOTH windows can move, which is a HAVING clause, and the
comparison is limited to the items with the most current spend -- a 40% rise on
a line bought once for 200 taka is not the finding a buyer opened this for.

## Weighted, not averaged

`sum(qty * price) / sum(qty)`. A plain mean of unit prices lets one small top-up
order at a premium swing the figure as much as the bulk order beside it.

Quantities are summed across lines regardless of order unit, as the price-trend
report and the PO price-history modal both do. An item bought in two different
units will show a distorted average in all three places, consistently.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, ExpressionWrapper, F, Max, Q
from django.db.models.functions import Coalesce

from analytics.core.cache import DOMAIN_PROCUREMENT, TTL_SERIES
from analytics.core.provider import AIMetric, register

from .base import MONEY_FIELD, TOP_N, ProcurementBase, money, total

FEATURE = 'procurement-reports'

#: Default period when the caller sends none.
DEFAULT_PERIOD_DAYS = 90

#: Shortest baseline. See the module docstring.
MIN_BASELINE_DAYS = 90

#: Items compared, by current spend. Bounds the HAVING result the ranking runs on.
COMPARE_LIMIT = 60

#: A move smaller than this is noise from rounding and small quantity changes.
NOISE_PCT = Decimal('1.0')

VALUE_BASE = ExpressionWrapper(
    F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
    output_field=MONEY_FIELD)


@register
class PriceMovers(ProcurementBase):

    key = 'procurement.prices'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_PROCUREMENT,)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'Which items are getting more or less expensive to buy, weighted '
        'average price against the prior period, ranked by cost impact.'
    )
    ai_metrics = (
        AIMetric('items_compared', unit='count'),
        AIMetric('net_impact', unit='currency'),
    )
    # `rising` is the more actionable finding (cost going up); `falling` is
    # always in the same response regardless of `?limit=`, the same
    # rising/falling-both-present shape `payroll.comparison`'s reconciliation
    # groups already established for a payload with more than one list.
    ai_list_field = 'rising'

    def windows(self):
        """`(baseline_start, current_start, current_end)` as dates."""
        end = self.context.date_to or self.today()
        start = self.context.date_from or (end - timedelta(days=DEFAULT_PERIOD_DAYS - 1))
        span = max((end - start).days + 1, MIN_BASELINE_DAYS)
        return start - timedelta(days=span), start, end

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'rising': [], 'falling': []})

        baseline_start, start, end = self.windows()
        in_current = Q(purchase_order__created_at__date__gte=start)
        in_baseline = Q(purchase_order__created_at__date__lt=start)

        rows = (self._po_lines(company_ids)
                .filter(unit_price__gt=0,
                        item__isnull=False,
                        purchase_order__created_at__date__gte=baseline_start,
                        purchase_order__created_at__date__lte=end)
                .values('item_id', 'item__name', 'item__sku')
                .annotate(
                    cur_qty=total('ordered_quantity', filter=in_current),
                    cur_value=total(VALUE_BASE, filter=in_current),
                    base_qty=total('ordered_quantity', filter=in_baseline),
                    base_value=total(VALUE_BASE, filter=in_baseline),
                    # Count whoever actually sold the item: the shop on the line
                    # for an employee purchase, else the PO's supplier.
                    suppliers=Count(
                        Coalesce('challan__supplier_id', 'purchase_order__supplier_id'),
                        distinct=True, filter=in_current,
                    ),
                    last_bought=Max('purchase_order__created_at', filter=in_current))
                .filter(cur_qty__gt=0, base_qty__gt=0)
                .order_by('-cur_value')[:COMPARE_LIMIT])

        movers = []
        for row in rows:
            current = Decimal(str(row['cur_value'])) / Decimal(str(row['cur_qty']))
            baseline = Decimal(str(row['base_value'])) / Decimal(str(row['base_qty']))
            if baseline <= 0:
                continue
            change = (current - baseline) / baseline * 100
            if abs(change) < NOISE_PCT:
                continue
            movers.append({
                'item_id': str(row['item_id']),
                'item': row['item__name'] or row['item__sku'] or 'Unnamed item',
                'sku': row['item__sku'] or '',
                'current_price': money(current),
                'baseline_price': money(baseline),
                'change_pct': str(change.quantize(Decimal('0.1'))),
                # What the move costs over the current period's quantity -- the
                # figure that ranks a 5% rise on steel above a 60% rise on tape.
                'impact': money((current - baseline) * Decimal(str(row['cur_qty']))),
                'spend': money(row['cur_value']),
                'supplier_count': row['suppliers'],
                'last_bought': row['last_bought'].date().isoformat() if row['last_bought'] else None,
            })

        rising = sorted((m for m in movers if Decimal(m['change_pct']) > 0),
                        key=lambda m: -Decimal(m['impact']))[:TOP_N]
        falling = sorted((m for m in movers if Decimal(m['change_pct']) < 0),
                         key=lambda m: Decimal(m['impact']))[:TOP_N]

        return self._envelope({
            'has_scope': True,
            'window': {
                'baseline_from': baseline_start.isoformat(),
                'from': start.isoformat(),
                'to': end.isoformat(),
            },
            'items_compared': len(rows),
            'rising': rising,
            'falling': falling,
            'net_impact': money(sum((Decimal(m['impact']) for m in movers), Decimal('0'))),
            'basis': (
                'Weighted average base-currency price on committed orders in the '
                'period, against the stretch before it. Only items bought in both '
                f'windows are compared, the {COMPARE_LIMIT} with the most spend first.'
            ),
        })
