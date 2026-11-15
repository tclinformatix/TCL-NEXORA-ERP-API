"""
Production endpoints -- `/api/analytics/production/*`. No logic here; see `service.py`.

Gated on `production-reports`, the feature the production report hub carries
(`production.reports.base.views.REPORT_FEATURE`), for the procurement tab's reason:
anyone who can run the report a widget summarises can see the widget.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError, ScopeDenied
from analytics.core.provider import get_provider

from . import registry  # noqa: F401  -- import side effect populates PROVIDERS
from .service import FEATURE

logger = logging.getLogger(__name__)


class ProductionAnalyticsViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def _serve_provider(self, request, provider_key, label):
        try:
            context = ERPAnalyticsContext.build(request)
            provider = get_provider(provider_key)(context)
            if not provider.is_permitted():
                raise ScopeDenied('You do not have access to this dashboard widget.')
            return Response(provider.run())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Production provider %s failed', provider_key)
            return Response({'error': f'The {label} could not be built.', 'code': 'ProviderError'}, status=500)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Output, yield, variance, WIP and utilisation."""
        return self._serve_provider(request, 'production.summary', 'production summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Output and variance per month."""
        return self._serve_provider(request, 'production.series', 'production trend')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='items')
    def items(self, request):
        """Products made, with unit cost and yield."""
        return self._serve_provider(request, 'production.items', 'products')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='work-centers')
    def work_centers(self, request):
        """Work-center utilisation."""
        return self._serve_provider(request, 'production.work_centers', 'work-center utilisation')
