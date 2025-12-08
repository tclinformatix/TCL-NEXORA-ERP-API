from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from .utils import DashboardUtils

import logging

logger = logging.getLogger(__name__)

class DashboardViewSet(viewsets.ViewSet):
    """ViewSet for dashboard and reports"""
    
    @property
    def project_management_dashboard_utils(self):
        return DashboardUtils(self.request)
    
    @action(detail=False, methods=['GET'], url_path='get-company-dashboard', permission_classes=[IsAuthenticated])
    def get_company_dashboard(self, request):
        """Get dashboard statistics for the company"""
        print(f"In dashboard")
        try:
            data = self.project_management_dashboard_utils.get_company_dashboard()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Unexpected error while fetching dashboard data", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching dashboard data"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )