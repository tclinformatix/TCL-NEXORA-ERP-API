"""
Inventory attention endpoint.

One action. Position, valuation, ageing and ABC already exist on
`inventory-dashboard/*` and `stock/analytics/*` and the catalogue points at them
directly; this adds only the question none of them answers -- what needs doing.

Gated on `stock-analytics`, the feature the analytics endpoints beside it
already carry, so a reader who can see the valuation can see what is wrong with
it without a second grant.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .service import InventoryService

logger = logging.getLogger(__name__)

FEATURE = 'stock-analytics'


class InventoryAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/inventory/*`"""

    permission_classes = [IsAuthenticated]

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Idle stock, shortfalls, expiry and held stock -- and what could not be checked."""
        try:
            service = InventoryService(ERPAnalyticsContext.build(request))
            return Response(service.attention())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Inventory attention list failed')
            return Response(
                {'error': 'The inventory attention list could not be built.',
                 'code': 'ProviderError'},
                status=500,
            )
