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

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError, ScopeDenied
from analytics.core.provider import get_provider

from . import registry  # noqa: F401  -- import side effect populates PROVIDERS
from .inbound import PURCHASING_VIEWERS
from .work import GRANTS

logger = logging.getLogger(__name__)

FEATURE = 'stock-analytics'


class InventoryAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/inventory/*`"""

    permission_classes = [IsAuthenticated]

    def _serve_provider(self, request, provider_key, label):
        """
        Registry lookup, permission re-check, then the provider's own cache
        and envelope (see `InventoryBase.run` / `InventoryService.run`).

        `is_permitted()` runs even though the action's own decorator(s)
        already gated the request -- see `FinanceAnalyticsViewSet._serve_provider`
        for why that is not redundant.
        """
        try:
            context = ERPAnalyticsContext.build(request)
            provider = get_provider(provider_key)(context)
            if not provider.is_permitted():
                raise ScopeDenied('You do not have access to this dashboard widget.')
            return Response(provider.run())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            # Logged in full, reported generically -- never `str(e)` in a body.
            logger.exception('Inventory provider %s failed', provider_key)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Idle stock, shortfalls, expiry and held stock -- and what could not be checked."""
        return self._serve_provider(request, 'inventory.attention', 'inventory attention list')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Stock position as at now: value, status, category, warehouse, shortage."""
        return self._serve_provider(request, 'inventory.summary', 'inventory summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='flow')
    def flow(self, request):
        """Received, consumed, turnover, top issued, cover and destinations over the period."""
        return self._serve_provider(request, 'inventory.flow', 'inventory movement flow')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Received and consumed value per month across the window."""
        return self._serve_provider(request, 'inventory.series', 'inventory trend')

    @require_hrm_permission(FEATURE, 'view')
    @require_any_permission(list(PURCHASING_VIEWERS))
    @action(detail=False, methods=['GET'], url_path='inbound')
    def inbound(self, request):
        """Goods on order and not yet received, and the receipts between dock and shelf."""
        return self._serve_provider(request, 'inventory.inbound', 'inbound goods')

    @require_any_permission(list(GRANTS))
    @action(detail=False, methods=['GET'], url_path='work')
    def work(self, request):
        """Stock documents the caller holds the grant to move forward, counted."""
        return self._serve_provider(request, 'inventory.work', 'inventory work queue')
