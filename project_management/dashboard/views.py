from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from .utils import DashboardUtils

import logging

logger = logging.getLogger(__name__)

class DashboardViewSet(viewsets.ViewSet):
    """ViewSet for dashboard and reports"""
    
    @property
    def project_management_dashboard_utils(self):
        return DashboardUtils(self.request)
    
    # Gated on `project:view`, which is what the payload is: project counts,
    # total project value and works by status for the caller's own company. It
    # carried no feature gate at all, so any authenticated user could read a
    # company's project portfolio value.
    #
    # Superseded by the Planning & Forecasting cockpit
    # (`dashboard/cockpit/portfolio-health/` and its siblings), which the
    # analytics workspace's Projects tab reuses. Kept rather than retired
    # because `tests/project_management/project_dashboard/dashboard_test.py`
    # asserts it, and because it is company-scoped from the caller's own grant
    # rather than from a parameter -- so unlike the HRM endpoints retired
    # alongside it, leaving it live discloses nothing.
    @require_hrm_permission('project', 'view')
    @action(detail=False, methods=['GET'], url_path='get-company-dashboard', permission_classes=[IsAuthenticated])
    def get_company_dashboard(self, request):
        """Get dashboard statistics for the company"""
        try:
            data = self.project_management_dashboard_utils.get_company_dashboard()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Unexpected error while fetching dashboard data", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching dashboard data"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )