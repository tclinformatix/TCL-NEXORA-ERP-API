"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   small/static filter option sources
"""
import logging

from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error

from ..base.report_context import ProductionReportContext
from ..base.rows import COST_DIMENSIONS
from ..base.views import REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)


def _choices(source):
    return [{'id': value, 'name': label} for value, label in source]


class ProductionReportCatalogueViewSet(viewsets.ViewSet):

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({'groups': groups, 'report_count': sum(len(g['reports']) for g in groups)},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build production report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        from production.production_order.models import OrderSource, OrderStatus, OutputRole
        try:
            context = ProductionReportContext(request)
            return Response({
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                'order_statuses': _choices(OrderStatus.choices),
                'order_sources': _choices(OrderSource.choices),
                'output_roles': _choices(OutputRole.choices),
                'group_by_options': _choices(COST_DIMENSIONS.items()),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build production report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
