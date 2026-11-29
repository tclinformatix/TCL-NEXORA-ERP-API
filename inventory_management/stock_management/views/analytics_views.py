import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error

from inventory_management.stock_management.utils.analytics_utils import InventoryAnalyticsUtils
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class InventoryAnalyticsViewSet(viewsets.ViewSet):
    """
    Read-only inventory analytics. Mounted at inventory-management/stock/analytics/.

    Endpoints (all require ?company_id=…):
        GET /valuation/          – on-hand value by item / category / warehouse / status
        GET /aging/              – days-on-hand buckets for AVAILABLE stock
        GET /abc/                – ABC classification by consumption value
        GET /gl-reconciliation/  – subledger value vs GL inventory account balance
    """

    @property
    def utils(self):
        return InventoryAnalyticsUtils(self.request)

    def _params(self, request):
        return {k: v for k, v in request.query_params.items()}

    def _run(self, fn, request):
        try:
            return Response(fn(self._params(request)), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('%s failed: %s', fn.__name__, e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('stock-analytics', 'view')  
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('utility_information failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('stock-analytics', 'view')
    @action(detail=False, methods=['GET'], url_path='valuation', permission_classes=[IsAuthenticated])
    def valuation(self, request):
        return self._run(self.utils.valuation, request)

    @require_hrm_permission('stock-analytics', 'view') 
    @action(detail=False, methods=['GET'], url_path='aging', permission_classes=[IsAuthenticated])
    def aging(self, request):
        return self._run(self.utils.aging, request)

    @require_hrm_permission('stock-analytics', 'view') 
    @action(detail=False, methods=['GET'], url_path='abc', permission_classes=[IsAuthenticated])
    def abc(self, request):
        return self._run(self.utils.abc_analysis, request)

    @require_hrm_permission('stock-analytics', 'view') 
    @action(detail=False, methods=['GET'], url_path='gl-reconciliation', permission_classes=[IsAuthenticated])
    def gl_reconciliation(self, request):
        return self._run(self.utils.gl_reconciliation, request)
