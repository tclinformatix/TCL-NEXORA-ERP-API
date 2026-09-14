"""
Inventory analytics endpoints.

`attention` answers what is wrong with the stock; `summary`, `flow`, `series`,
`inbound` and `work` were added with the dashboard redesign and follow the
procurement split -- no logic here, the rules live in the modules.

## Gates, all existing grants

Everything that reads stock is gated on `stock-analytics`, the feature the
stock analytics endpoints beside it already carry. Two exceptions:

  * `inbound` also requires a purchasing grant (`purchase-order:view` or
    `procurement-reports:view`) -- pending order values are procurement data.
  * `work` counts documents the caller can move forward and is gated on ANY of
    the grants that move them (`work.GRANTS`), the grants the list pages and
    create endpoints already check.

## Cached, keyed by scope, window, warehouse and location

Every action goes through `analytics.core.cache` with the inventory domain in
its key, so a stock document or master being saved retires the entry after
commit (`analytics.signals`). The permission gate runs in the decorator before
the cache is read. `cache.key_for` knows nothing about warehouses or locations,
so both go in `extra` -- two callers with one company and different location
grants must never share an entry. `work` adds the grants it holds.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_any_permission, require_hrm_permission

from analytics.core import cache as analytics_cache
from analytics.core.cache import (
    DOMAIN_INVENTORY, DOMAIN_PROCUREMENT, TTL_SERIES, TTL_TODAY,
)
from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .base import InventoryBase
from .flow import MovementFlow
from .inbound import InboundGoods
from .service import InventoryService
from .summary import PositionSummary
from .work import GRANTS, WorkQueue

logger = logging.getLogger(__name__)

FEATURE = 'stock-analytics'

#: Either purchasing grant opens the inbound figures.
PURCHASING_VIEWERS = [('purchase-order', 'view'), ('procurement-reports', 'view')]

STOCK = (DOMAIN_INVENTORY,)
STOCK_AND_ORDERS = (DOMAIN_INVENTORY, DOMAIN_PROCUREMENT)


class InventoryAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/inventory/*`"""

    permission_classes = [IsAuthenticated]

    def _serve(self, request, key, build, label, ttl, domains, extra=None):
        """
        Build the context, answer from cache or `build(context)`, never leak.

        `extra` is a callable of the context, for inputs outside the standard
        key; the warehouse and location fingerprint are always part of it.
        """
        try:
            context = ERPAnalyticsContext.build(request)
            key_extra = InventoryBase.cache_extra(context)
            if extra:
                key_extra.update(extra(context))
            cache_key = analytics_cache.key_for(
                f'inventory.{key}', context, domains=domains, extra=key_extra)

            if not context.refresh:
                cached = analytics_cache.get(cache_key)
                if cached is not None:
                    return Response({**cached, 'cache': 'hit'})

            payload = build(context)
            analytics_cache.set(cache_key, payload, ttl)
            return Response({**payload, 'cache': 'miss'})
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            # Logged in full, reported generically -- never `str(e)` in a body.
            logger.exception('Inventory %s failed', label)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Idle stock, shortfalls, expiry and held stock -- and what could not be checked."""
        return self._serve(request, 'attention', lambda c: InventoryService(c).attention(),
                           'inventory attention list', TTL_TODAY, STOCK)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Stock position as at now: value, status, category, warehouse, shortage."""
        return self._serve(request, 'summary', lambda c: PositionSummary(c).build(),
                           'inventory summary', TTL_TODAY, STOCK)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='flow')
    def flow(self, request):
        """Received, consumed, turnover, top issued, cover and destinations over the period."""
        return self._serve(request, 'flow', lambda c: MovementFlow(c).build(),
                           'inventory movement flow', TTL_SERIES, STOCK)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Received and consumed value per month across the window."""
        return self._serve(request, 'series', lambda c: MovementFlow(c).series(),
                           'inventory trend', TTL_SERIES, STOCK)

    @require_hrm_permission(FEATURE, 'view')
    @require_any_permission(PURCHASING_VIEWERS)
    @action(detail=False, methods=['GET'], url_path='inbound')
    def inbound(self, request):
        """Goods on order and not yet received, and the receipts between dock and shelf."""
        return self._serve(request, 'inbound', lambda c: InboundGoods(c).build(),
                           'inbound goods', TTL_TODAY, STOCK_AND_ORDERS)

    @require_any_permission(list(GRANTS))
    @action(detail=False, methods=['GET'], url_path='work')
    def work(self, request):
        """Stock documents the caller holds the grant to move forward, counted."""
        return self._serve(
            request, 'work', lambda c: WorkQueue(c).build(),
            'inventory work queue', TTL_TODAY, STOCK_AND_ORDERS,
            extra=lambda c: {'grants': WorkQueue(c).held()})
