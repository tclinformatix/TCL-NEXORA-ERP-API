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

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError, ScopeDenied
from analytics.core.provider import get_provider

from . import registry  # noqa: F401  -- import side effect populates PROVIDERS
from .work import GRANTS

logger = logging.getLogger(__name__)

FEATURE = 'procurement-reports'


class ProcurementAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/procurement/*`"""

    permission_classes = [IsAuthenticated]

    def _serve_provider(self, request, provider_key, label):
        """
        Registry lookup, permission re-check, then the provider's own cache
        and envelope (see `ProcurementBase.run`).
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
            # Logged in full, reported generically -- the old dashboards put
            # `str(e)` in the body, which leaked table names to anyone who could
            # provoke a failure.
            logger.exception('Procurement provider %s failed', provider_key)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Pipeline, orders, ordered-to-billed flow, payables and top suppliers."""
        return self._serve_provider(request, 'procurement.summary', 'procurement summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Ordered and received value per month across the period."""
        return self._serve_provider(request, 'procurement.series', 'procurement trend')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Procurement work waiting on somebody -- late deliveries, first of all."""
        return self._serve_provider(
            request, 'procurement.attention', 'procurement attention list')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='prices')
    def prices(self, request):
        """Items whose weighted purchase price moved most against the stretch before."""
        return self._serve_provider(request, 'procurement.prices', 'price movement')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='payables')
    def payables(self, request):
        """What each supplier is owed, aged, and the bills on their way to being owed."""
        return self._serve_provider(request, 'procurement.payables', 'supplier payables')

    @require_any_permission(list(GRANTS))
    @action(detail=False, methods=['GET'], url_path='work')
    def work(self, request):
        """Documents the caller holds the grant to move forward, counted."""
        return self._serve_provider(request, 'procurement.work', 'procurement work queue')
