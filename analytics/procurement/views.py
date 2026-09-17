"""
Procurement endpoints.

Six actions over four modules, no logic here -- the domain rules all live in
`procurement.reports.base`, which the modules read through rather than around.

Gated on `procurement-reports`, the feature the procurement report hub already
carries (`procurement.reports.base.views.REPORT_FEATURE`). Reusing it means
anyone who can already run a commitment report can see the tab that summarises
one, and nobody needs a second grant to reach a page whose every number they
could already produce as a PDF.

The one exception is `work`, which counts documents the caller can move forward
and is gated on ANY of the grants that move them (`work.GRANTS`) -- the same
grants the list pages and create endpoints already check.

## Cached, keyed by scope and window

Every action goes through `analytics.core.cache` with the procurement domain in
its key, so a purchase order, receipt or bill being saved retires the entry
after commit (`analytics.signals`). The permission gate runs in the decorator
before the cache is read, which is what makes a scope-keyed entry safe to share.
`work` is the one answer that depends on the caller's grants beyond the gate,
so the grants it holds are part of its key.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_any_permission, require_hrm_permission

from analytics.core import cache as analytics_cache
from analytics.core.cache import (
    DOMAIN_PAYABLES, DOMAIN_PROCUREMENT, TTL_SERIES, TTL_TODAY,
)
from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .payables import SupplierPayables
from .prices import PriceMovers
from .service import ProcurementService
from .work import GRANTS, WorkQueue

logger = logging.getLogger(__name__)

FEATURE = 'procurement-reports'

PIPELINE = (DOMAIN_PROCUREMENT,)
OWED = (DOMAIN_PROCUREMENT, DOMAIN_PAYABLES)


class ProcurementAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/procurement/*`"""

    permission_classes = [IsAuthenticated]

    def _serve(self, request, key, build, label, ttl, domains, extra=None):
        """
        Build the context, answer from cache or `build(context)`, never leak.

        `extra` is a callable of the context, for inputs outside the standard
        key -- evaluated only when the cache is actually consulted.
        """
        try:
            context = ERPAnalyticsContext.build(request)
            cache_key = analytics_cache.key_for(
                f'procurement.{key}', context, domains=domains,
                extra=extra(context) if extra else None)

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
            # Logged in full, reported generically -- the old dashboards put
            # `str(e)` in the body, which leaked table names to anyone who could
            # provoke a failure.
            logger.exception('Procurement %s failed', label)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Pipeline, orders, ordered-to-billed flow, payables and top suppliers."""
        return self._serve(request, 'summary', lambda c: ProcurementService(c).summary(),
                           'procurement summary', TTL_SERIES, OWED)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Ordered and received value per month across the period."""
        return self._serve(request, 'series', lambda c: ProcurementService(c).series(),
                           'procurement trend', TTL_SERIES, PIPELINE)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Procurement work waiting on somebody -- late deliveries, first of all."""
        return self._serve(request, 'attention', lambda c: ProcurementService(c).attention(),
                           'procurement attention list', TTL_TODAY, OWED)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='prices')
    def prices(self, request):
        """Items whose weighted purchase price moved most against the stretch before."""
        return self._serve(request, 'prices', lambda c: PriceMovers(c).build(),
                           'price movement', TTL_SERIES, PIPELINE)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='payables')
    def payables(self, request):
        """What each supplier is owed, aged, and the bills on their way to being owed."""
        return self._serve(request, 'payables', lambda c: SupplierPayables(c).build(),
                           'supplier payables', TTL_SERIES, OWED)

    @require_any_permission(list(GRANTS))
    @action(detail=False, methods=['GET'], url_path='work')
    def work(self, request):
        """Documents the caller holds the grant to move forward, counted."""
        return self._serve(
            request, 'work', lambda c: WorkQueue(c).build(),
            'procurement work queue', TTL_TODAY, OWED,
            extra=lambda c: {'grants': WorkQueue(c).held()})
