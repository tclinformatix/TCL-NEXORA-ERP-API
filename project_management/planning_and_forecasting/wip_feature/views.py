"""
WIP read + analytics ViewSet (Phase 11).

Relocated from ``inventory_management/work_in_progress`` into Planning & Forecasting.
Read-only subledger surfaces; the full construction WIP report is added in G2.

Endpoints (under /api/project-management/wip/):
    GET fetch-balances   – outstanding WIP balances (filter: company_id, project_code)
    GET fetch-ledger     – WIP entries (filter: company_id, project_code, status, direction, date_from/to)
    GET analytics        – chart-ready stats: summary + by_project / by_category / by_status / monthly_trend
"""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.pagination_utils import Pagination

from .utils.wip_report_utils import WIPReportUtils
from ..serializers.wip_serializer import WIPEntrySerializer, WIPBalanceSerializer

logger = logging.getLogger(__name__)

FEATURE = 'wip'


class WIPViewSet(viewsets.ViewSet):
    """Read + analytics surface for Work In Progress."""

    FEATURE = FEATURE
    pagination_class = Pagination

    @property
    def report_utils(self):
        return WIPReportUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-balances', permission_classes=[IsAuthenticated])
    def fetch_balances(self, request):
        try:
            qs = self.report_utils.balances()
            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(WIPBalanceSerializer(page, many=True).data)
            return Response({'results': WIPBalanceSerializer(qs, many=True).data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP balances fetch failed', exc_info=True)
            return Response({'error': f'Error fetching WIP balances: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-ledger', permission_classes=[IsAuthenticated])
    def fetch_ledger(self, request):
        try:
            qs = self.report_utils.ledger()
            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(WIPEntrySerializer(page, many=True).data)
            return Response({'results': WIPEntrySerializer(qs, many=True).data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP ledger fetch failed', exc_info=True)
            return Response({'error': f'Error fetching WIP ledger: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='analytics', permission_classes=[IsAuthenticated])
    def analytics(self, request):
        try:
            return Response(self.report_utils.analytics(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP analytics failed', exc_info=True)
            return Response({'error': f'Error building WIP analytics: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
