import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

from inventory_management.warehouse_management.utils.dashboard_utils import WarehouseDashboardUtils

logger = logging.getLogger(__name__)


class InventoryDashboardViewSet(viewsets.ViewSet):
    """
    Read-only inventory dashboards. Mounted at inventory-management/inventory-dashboard/.

    Endpoints (all require ?company_id=…):
        GET /company-summary/    – company-wide inventory overview (KPIs, warnings,
                                   distributions, movement trend, action queue).
        GET /warehouse-summary/  – single warehouse panel (?warehouse_id=… required).
    """

    @property
    def utils(self):
        return WarehouseDashboardUtils(self.request)

    def _params(self, request):
        return {k: v for k, v in request.query_params.items()}

    def _run(self, fn, request):
        try:
            return Response(fn(self._params(request)), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('%s failed: %s', fn.__name__, e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('warehouse-management', 'view')
    @action(detail=False, methods=['GET'], url_path='company-summary', permission_classes=[IsAuthenticated])
    def company_summary(self, request):
        return self._run(self.utils.company_summary, request)

    @require_hrm_permission('warehouse-management', 'view')
    @action(detail=False, methods=['GET'], url_path='warehouse-summary', permission_classes=[IsAuthenticated])
    def warehouse_summary(self, request):
        return self._run(self.utils.warehouse_summary, request)
