"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   small/static filter option sources

Anything that can grow without bound (customers, items, employees) lives under
``reports/lookups/`` — see ``base.lookup_views``.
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

from ..base.report_context import SalesReportContext
from ..base.views import REPORT_FEATURE
from ..base.documents import KIND_LABELS
from ..note_register.utils import KINDS as NOTE_KINDS
from ..sales_analysis.utils import DIMENSIONS
from .registry import catalogue

logger = logging.getLogger(__name__)


def _choices(source):
    return [{'id': value, 'name': label} for value, label in source]


class SalesReportCatalogueViewSet(viewsets.ViewSet):

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({'groups': groups, 'report_count': sum(len(g['reports']) for g in groups)},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build sales report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        from sales.delivery.models import DeliveryStatus
        from sales.sales_return.models import NoteStatus
        try:
            context = SalesReportContext(request)
            return Response({
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                'group_by_options': [{'id': key, 'name': label} for key, (_, label) in DIMENSIONS.items()],
                'document_kinds': _choices(KIND_LABELS.items()),
                'note_kinds': _choices(NOTE_KINDS.items()),
                'note_statuses': _choices(NoteStatus.choices),
                'delivery_statuses': _choices(DeliveryStatus.choices),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build sales report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
