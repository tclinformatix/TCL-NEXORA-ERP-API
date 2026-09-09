"""
Finance & accounting endpoints.

Three actions, one service, no logic here -- the ledger rules all live in
`accounting.reports.base`, which these read through rather than around.

Gated on `accounting-reports`, the feature the accounting report hub already
carries. Reusing it means anyone who can already run a trial balance can see the
tab that summarises one, and nobody needs a second grant to reach a page whose
every number they could already produce as a PDF.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .service import FinanceService

logger = logging.getLogger(__name__)

FEATURE = 'accounting-reports'


class FinanceAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/finance/*`"""

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return FinanceService(ERPAnalyticsContext.build(request))

    def _serve(self, request, method, label):
        try:
            return Response(getattr(self._service(request), method)())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            # Logged in full, reported generically. The old dashboards put
            # `str(e)` in the body, which leaked table names to anyone who could
            # provoke a failure.
            logger.exception('Finance %s failed', label)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Position, performance and receivables as at a date."""
        return self._serve(request, 'summary', 'financial summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Income and expenditure per month across the period."""
        return self._serve(request, 'series', 'financial trend')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Ledger work waiting on somebody -- unposted vouchers, first of all."""
        return self._serve(request, 'attention', 'finance attention list')
