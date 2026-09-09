"""
Procurement endpoints.

Three actions, one service, no logic here -- the domain rules all live in
`procurement.reports.base`, which the service reads through rather than around.

Gated on `procurement-reports`, the feature the procurement report hub already
carries (`procurement.reports.base.views.REPORT_FEATURE`). Reusing it means
anyone who can already run a commitment report can see the tab that summarises
one, and nobody needs a second grant to reach a page whose every number they
could already produce as a PDF.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .service import ProcurementService

logger = logging.getLogger(__name__)

FEATURE = 'procurement-reports'


class ProcurementAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/procurement/*`"""

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return ProcurementService(ERPAnalyticsContext.build(request))

    def _serve(self, request, method, label):
        try:
            return Response(getattr(self._service(request), method)())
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
        return self._serve(request, 'summary', 'procurement summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Ordered and received value per month across the period."""
        return self._serve(request, 'series', 'procurement trend')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Procurement work waiting on somebody -- late deliveries, first of all."""
        return self._serve(request, 'attention', 'procurement attention list')
