"""
Inventory attention: the three checks the stock reports already know how to run.

Position, valuation, ageing and ABC are NOT here. They are already served, and
already permission-gated, by `inventory-dashboard/*` and `stock/analytics/*`;
the catalogue points the tab straight at them. Duplicating them here would put a
second copy of the valuation rule in the codebase, which is exactly what section
2 of the plan forbids -- and there is only one valuation rule worth having, the
one `costing_service.effective_method(item)` picks per item.

What was missing is a single call that answers "what needs doing". This is it.

## A check that cannot run is not a check that found nothing

Each of the three checks needs an input, and on this deployment two of those
inputs do not exist:

  * **Below minimum** needs `Item.min_stock_level`. All 2,013 items have it set
    to zero -- not null, zero -- so there is no threshold to test against
    anywhere. The reorder report answers this honestly within its own terms and
    prints "Items Below Minimum: 0", which on this data reads as "nothing needs
    ordering" when the truth is "nobody has said what any minimum is".
  * **Expiring stock** needs batch-tracked balances. There are none at all, so
    there is nothing that has an expiry date to check.
  * **Idle stock** needs the movement ledger, which has 2,844 rows. It runs, and
    it finds that 323m of 390m has not moved in over 180 days.

So the response carries two lists. `groups` is work; `unavailable` is checks
that could not run, each with the reason. The distinction is the whole point:
a zero with no explanation beside it is a claim about the business, and here it
would be a false one.

## Nothing here defines an inventory rule

The idle-stock bands, the movement types that count as consumption, and the
rule that a never-issued item is aged from its first receipt all come from
`inventory_management.reports.dead_stock`, imported rather than restated. A test
asserts the tab and that report classify the same stock the same way.
"""

from datetime import date
from decimal import Decimal

from django.db.models import Max, Min, Sum
from django.utils import timezone

from inventory_management.models import Item
from inventory_management.reports.dead_stock.utils import (
    BANDS as IDLE_BANDS, CONSUMING_TYPES, classify as classify_idle,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockStatus, WarehouseStockBalance,
)
from inventory_management.warehouse_management.utils.warehouse_scope import WarehouseScope

from analytics.core import cache as analytics_cache
from analytics.core.cache import DOMAIN_INVENTORY, TTL_TODAY
from analytics.core.provider import AIMetric, AnalyticsProvider, register

SERVICE = 'erp'
FEATURE = 'stock-analytics'
ZERO = Decimal('0.00')

#: Rows returned per group. The full list is the matching report.
TOP_N = 8

#: The idle bands that are somebody's problem. `BANDS` also carries "fast
#: moving" and "slow moving", which are the healthy states -- listing them on an
#: attention panel would bury the two that matter under two that do not.
ACTIONABLE_IDLE_BANDS = {
    IDLE_BANDS[2][0]: 'warning',   # Non-moving (90 - 180 days)
    IDLE_BANDS[3][0]: 'danger',    # Dead stock (over 180 days / never issued)
}

#: Stock held back from use. Distinct from idle stock: this is quality state,
#: not movement, and somebody has to inspect or write it off.
HELD_STATUSES = (StockStatus.QUARANTINE, StockStatus.REJECTED)


def _money(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def _shown(value, places='0.01'):
    """
    A number for a human to read inside a sentence, with thousands separators.

    Deliberately NOT what `_money` and `_qty` return: those go into fields the
    client parses with `Number()`, and a comma would silently turn 19,248,525
    into NaN. Notes are prose and never parsed.
    """
    return f'{Decimal(str(value or 0)).quantize(Decimal(places)):,}'


@register
class InventoryService(AnalyticsProvider):
    """The inventory tab's attention list, for the caller's companies."""

    key = 'inventory.attention'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_INVENTORY,)
    cache_ttl = TTL_TODAY

    # The ERP twin of `finance.alerts` and `hr.leave_summary`'s "what needs
    # doing" shape -- see docs/claude-tasks/ai-request-understanding/plan.md.
    ai_summary = (
        'What needs attention in stock right now -- idle stock, items below '
        'their minimum, expiring or quarantined stock -- ranked most severe '
        'first, for the caller\'s warehouses.'
    )
    ai_metrics = (
        AIMetric('total', unit='count', definition_key='inventory.attention.total'),
        AIMetric('group_count', unit='count'),
        AIMetric('by_severity', unit='count_by_severity'),
    )
    ai_list_field = 'groups'

    # ------------------------------------------------------------------

    def company_ids(self):
        return list(self.context.scoped_company_ids)

    def _envelope(self, data):
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            'is_stale': False,
            'data': data,
        }

    def cache_extra(self):
        """Same wh/loc key inputs as `InventoryBase.cache_extra` -- see there."""
        return {
            'wh': self.context.warehouse_id or 'all',
            'loc': self.scope.fingerprint(),
        }

    def run(self):
        """See `InventoryBase.run` -- `attention()` already wraps its own
        envelope, so this caches and returns that whole, not raw data."""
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

    def build(self):
        return self.attention()

    @property
    def scope(self):
        """The caller's visible warehouses -- resolved once, see `warehouse_scope`."""
        if not hasattr(self, '_scope'):
            self._scope = WarehouseScope.for_context(self.context)
        return self._scope

    def _balances(self, company_ids):
        """
        Stock balances for the caller's companies, in warehouses they may see.

        `WarehouseStockBalance` carries a direct `company` FK, so the company
        needs none of the union traversal a goods receipt does; the location
        grant is the shared warehouse scope.
        """
        queryset = self.scope.narrow(
            WarehouseStockBalance.objects.filter(company_id__in=company_ids))
        if self.context.warehouse_id:
            queryset = queryset.filter(warehouse_id=self.context.warehouse_id)
        return queryset

    # ------------------------------------------------------------------

    def attention(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({
                'has_scope': False, 'groups': [], 'unavailable': [], 'total': 0,
            })

        groups = []
        unavailable = []

        for check in (self._idle_stock, self._below_minimum, self._expiring, self._held):
            found, reason = check(company_ids)
            if reason is not None:
                unavailable.append(reason)
            groups.extend(found)

        by_severity = {}
        for group in groups:
            by_severity[group['severity']] = by_severity.get(group['severity'], 0) + 1

        return self._envelope({
            'has_scope': True,
            'as_of': (self.context.as_of or date.today()).isoformat(),
            'total': sum(group['count'] for group in groups),
            'group_count': len(groups),
            'by_severity': by_severity,
            'groups': groups,
            'unavailable': unavailable,
        })

    # ------------------------------------------------------------------
    # 1. idle stock -- runs

    def _idle_stock(self, company_ids):
        """
        Stock that has not moved, classified exactly as the dead-stock report
        classifies it: by days since the last *consuming* movement, and for
        something never issued, by days since its first receipt -- so a delivery
        that arrived yesterday is not branded dead on arrival.

        A value-only write-down is not movement and does not reset the clock;
        that is `CONSUMING_TYPES`, imported.
        """
        today = self.context.as_of or date.today()
        balances = list(
            self._balances(company_ids)
            .filter(quantity__gt=0, stock_status=StockStatus.AVAILABLE)
            .select_related('item', 'warehouse')
        )
        if not balances:
            return [], None

        pairs = [(balance.item_id, balance.warehouse_id) for balance in balances]
        last_issue = self._last_issue(company_ids, pairs)
        first_receipt = self._first_receipt(company_ids, pairs)

        buckets = {}
        for balance in balances:
            key = (balance.item_id, balance.warehouse_id)
            anchor = last_issue.get(key) or first_receipt.get(key)
            days = (today - anchor).days if anchor else 0
            band = classify_idle(days)
            if band not in ACTIONABLE_IDLE_BANDS:
                continue
            bucket = buckets.setdefault(band, {'value': ZERO, 'rows': []})
            bucket['value'] += Decimal(str(balance.total_value or 0))
            bucket['rows'].append((balance, days))

        groups = []
        for band, severity in ACTIONABLE_IDLE_BANDS.items():
            bucket = buckets.get(band)
            if not bucket:
                continue
            rows = sorted(bucket['rows'],
                          key=lambda entry: Decimal(str(entry[0].total_value or 0)),
                          reverse=True)[:TOP_N]
            groups.append({
                'key': f"stock_idle_{'dead' if severity == 'danger' else 'non_moving'}",
                'label': band,
                'severity': severity,
                'count': len(bucket['rows']),
                'value': _money(bucket['value']),
                'why': (
                    'Measured from the last issue out, or from first receipt for '
                    'stock never issued. Working capital sitting still.'
                ),
                'rows': [{
                    'id': str(balance.pk),
                    'item_id': str(balance.item_id),
                    'warehouse_id': str(balance.warehouse_id),
                    'title': balance.item.name,
                    'subtitle': balance.warehouse.name,
                    'note': (
                        f'{_shown(balance.quantity, "0.001")} on hand, '
                        f'{_shown(balance.total_value)} - idle {days} days'
                    ),
                } for balance, days in rows],
            })
        return groups, None

    @staticmethod
    def _last_issue(company_ids, pairs):
        rows = (InventoryStockLedger.objects
                .filter(company_id__in=company_ids, is_reversal=False,
                        movement_type__in=CONSUMING_TYPES,
                        item_id__in={item for item, _ in pairs},
                        warehouse_id__in={warehouse for _, warehouse in pairs})
                .values('item_id', 'warehouse_id')
                .annotate(last_date=Max('date')))
        return {(row['item_id'], row['warehouse_id']): row['last_date'] for row in rows}

    @staticmethod
    def _first_receipt(company_ids, pairs):
        rows = (InventoryStockLedger.objects
                .filter(company_id__in=company_ids, quantity_in__gt=0, is_reversal=False,
                        item_id__in={item for item, _ in pairs},
                        warehouse_id__in={warehouse for _, warehouse in pairs})
                .values('item_id', 'warehouse_id')
                .annotate(first_date=Min('date')))
        return {(row['item_id'], row['warehouse_id']): row['first_date'] for row in rows}

    # ------------------------------------------------------------------
    # 2. below minimum -- needs a minimum to exist

    def _below_minimum(self, company_ids):
        """
        Items whose available-to-promise has fallen under their minimum level.

        Available-to-promise, not gross on hand: stock already reserved against
        open demand cannot cover a new requirement, so counting it understates
        the shortage. That is the reorder report's rule and it is kept here even
        though every `reserved_quantity` in this deployment is zero -- the day
        one is not, the number must already be right.

        `min_stock_level = 0` means no policy, so it is not a shortfall of zero;
        it is not a question this data can answer. When NO item has one, the
        check reports itself unavailable rather than returning an empty queue
        that reads as "everything is well stocked".
        """
        items = Item.objects.filter(
            company_id__in=company_ids, is_active=True, is_stock_item=True)
        with_policy = items.filter(min_stock_level__gt=0)

        if not with_policy.exists():
            return [], {
                'key': 'stock_below_minimum',
                'label': 'Items below minimum stock',
                'reason': (
                    'No item has a minimum stock level set, so there is no '
                    'threshold to compare available stock against.'
                ),
                'fix': (
                    'Set Item.min_stock_level (and reorder_qty) on the items '
                    'that should be replenished automatically.'
                ),
            }

        position = {
            row['item_id']: row for row in
            self._balances(company_ids)
            .filter(stock_status=StockStatus.AVAILABLE)
            .values('item_id')
            .annotate(on_hand=Sum('quantity'), reserved=Sum('reserved_quantity'))
        }

        rows = []
        shortfall_value = ZERO
        for item in with_policy.select_related('base_uom'):
            snapshot = position.get(item.id, {})
            on_hand = Decimal(str(snapshot.get('on_hand') or 0))
            reserved = Decimal(str(snapshot.get('reserved') or 0))
            available = on_hand - reserved
            minimum = Decimal(str(item.min_stock_level or 0))
            shortfall = max(minimum - available, Decimal('0'))
            if shortfall <= 0:
                continue
            suggested = max(shortfall, Decimal(str(item.reorder_qty or 0)))
            rows.append({
                'item': item, 'available': available,
                'minimum': minimum, 'shortfall': shortfall, 'suggested': suggested,
                'out': available <= 0,
            })
            shortfall_value += shortfall

        if not rows:
            return [], None

        rows.sort(key=lambda row: row['shortfall'], reverse=True)
        out_of_stock = sum(1 for row in rows if row['out'])
        return [{
            'key': 'stock_below_minimum',
            'label': 'Items below minimum stock',
            'severity': 'danger' if out_of_stock else 'warning',
            'count': len(rows),
            'value': None,
            'why': (
                'Available-to-promise is under the item\'s minimum level. '
                f'{out_of_stock} of these are out of stock entirely. '
                'Reserved stock does not count as available.'
            ),
            'rows': [{
                'id': str(row['item'].pk),
                'item_id': str(row['item'].pk),
                'title': row['item'].name,
                'subtitle': row['item'].sku,
                'note': (
                    f'{_shown(row["available"], "0.001")} available against a minimum '
                    f'of {_shown(row["minimum"], "0.001")} - '
                    f'order {_shown(row["suggested"], "0.001")}'
                ),
            } for row in rows[:TOP_N]],
        }], None

    # ------------------------------------------------------------------
    # 3. expiring stock -- needs a batch to exist

    def _expiring(self, company_ids):
        """
        Batch-tracked stock at or near its expiry date.

        Every quality bucket counts, not just Available: quarantined stock
        expires on exactly the same date and is the easiest to forget, sitting
        as it does in a corner waiting for an inspection. That is the batch
        expiry report's rule.
        """
        batched = self._balances(company_ids).filter(
            batch__isnull=False, quantity__gt=0)

        if not batched.exists():
            return [], {
                'key': 'stock_expiring',
                'label': 'Stock at or near expiry',
                'reason': (
                    'No stock is batch-tracked, and an expiry date lives on the '
                    'batch. Nothing on hand has one to check.'
                ),
                'fix': (
                    'Receive batch-tracked items against a batch with an expiry '
                    'date to make this check meaningful.'
                ),
            }

        today = self.context.as_of or date.today()
        rows = []
        expired_value = ZERO
        for balance in (batched.select_related('item', 'warehouse', 'batch')
                        .order_by('batch__expiry_date')):
            expiry = balance.batch.expiry_date
            if expiry is None:
                continue
            days = (expiry - today).days
            if days > 30:
                continue
            rows.append((balance, days))
            expired_value += Decimal(str(balance.total_value or 0))

        # A batch with no expiry date recorded is a data gap, not a risk, and
        # the report gives it its own band rather than dropping it. Counted
        # separately here for the same reason.
        undated = batched.filter(batch__expiry_date__isnull=True).count()
        extra = []
        if undated:
            extra.append({
                'key': 'stock_batch_undated',
                'label': 'Batch stock with no expiry date',
                'severity': 'warning',
                'count': undated,
                'value': None,
                'why': (
                    'Batch-tracked and undated. Not a risk on its own -- a gap '
                    'that stops the expiry check from seeing this stock at all.'
                ),
                'rows': [],
            })

        if not rows:
            return extra, None

        return [{
            'key': 'stock_expiring',
            'label': 'Stock expired or expiring within 30 days',
            'severity': 'danger',
            'count': len(rows),
            'value': _money(expired_value),
            'why': (
                'Includes quarantined and rejected stock, which expires on the '
                'same date as anything else and is the easiest to overlook.'
            ),
            'rows': [{
                'id': str(balance.pk),
                    'item_id': str(balance.item_id),
                    'warehouse_id': str(balance.warehouse_id),
                'title': balance.item.name,
                'subtitle': f'{balance.warehouse.name} - batch {balance.batch.batch_number}',
                'note': (
                    f'{_shown(balance.quantity, "0.001")} - '
                    + ('expired ' + str(-days) + ' days ago' if days < 0
                       else f'expires in {days} days')
                ),
            } for balance, days in rows[:TOP_N]],
        }] + extra, None

    # ------------------------------------------------------------------
    # 4. held stock -- runs, and a zero here is a real zero

    def _held(self, company_ids):
        """
        Stock in quarantine or rejected: received, paid for, and unusable until
        somebody inspects or writes it off.

        Unlike the two checks above, an empty result here means what it looks
        like -- the statuses exist on every balance row, so "none held" is a
        fact about the stock rather than about the configuration.
        """
        held = (self._balances(company_ids)
                .filter(stock_status__in=HELD_STATUSES, quantity__gt=0)
                .select_related('item', 'warehouse'))

        count = held.count()
        if not count:
            return [], None

        total = held.aggregate(value=Sum('total_value'))['value']
        rows = held.order_by('-total_value')[:TOP_N]
        labels = dict(StockStatus.choices)
        return [{
            'key': 'stock_held',
            'label': 'Stock quarantined or rejected',
            'severity': 'warning',
            'count': count,
            'value': _money(total),
            'why': (
                'Received but not usable. It is counted in the inventory value '
                'above and cannot be issued against any requirement.'
            ),
            'rows': [{
                'id': str(balance.pk),
                    'item_id': str(balance.item_id),
                    'warehouse_id': str(balance.warehouse_id),
                'title': balance.item.name,
                'subtitle': balance.warehouse.name,
                'note': (
                    f'{labels.get(balance.stock_status, balance.stock_status)} - '
                    f'{_shown(balance.quantity, "0.001")}, '
                    f'{_shown(balance.total_value)}'
                ),
            } for balance in rows],
        }], None
