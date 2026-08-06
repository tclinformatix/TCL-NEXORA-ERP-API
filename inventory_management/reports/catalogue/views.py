"""
Hub metadata endpoints.

    GET reports/catalogue/           the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/     filter option sources for a company
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error

from inventory_management.manage_material_recieve.models import GoodsReceiptNoteStatus
from inventory_management.models import Item, ItemCategory, SerialNumber
from inventory_management.quality_control.models import (
    QCInspectionStatus, QCLineDisposition,
)
from inventory_management.stock_adjustment.models import (
    PhysicalCount, StockAdjustmentReason, StockAdjustmentStatus,
)
from inventory_management.stock_management.models import (
    StockMovementType, StockReservation, StockStatus,
)
from inventory_management.stock_transfer.models import StockTransferStatus
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from ..base.report_context import InventoryReportContext
from ..base.views import REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)


class InventoryReportCatalogueViewSet(viewsets.ViewSet):

    @property
    def user_accessible(self):
        return UserAccessServiceUtils(self.request)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            context = InventoryReportContext(request)
            def choices(source):
                return [{'id': value, 'name': label} for value, label in source]

            payload = {
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                'stock_statuses': choices(StockStatus.choices),
                'movement_types': choices(StockMovementType.choices),
                'grn_statuses': choices(GoodsReceiptNoteStatus.choices),
                'transfer_statuses': choices(StockTransferStatus.choices),
                'adjustment_statuses': choices(StockAdjustmentStatus.choices),
                'adjustment_reasons': choices(StockAdjustmentReason.choices),
                'count_statuses': choices(PhysicalCount.STATUS),
                'qc_statuses': choices(QCInspectionStatus.choices),
                'qc_dispositions': choices(QCLineDisposition.choices),
                'serial_statuses': choices(SerialNumber.SerialStatus.choices),
                # 'ALL' is meaningful here: the report defaults to ACTIVE only,
                # because only an active reservation reduces available-to-promise.
                'reservation_statuses': ([{'id': 'ALL', 'name': 'All Statuses'}]
                                         + choices(StockReservation.ReservationStatus.choices)),
                'warehouses': [],
                'categories': [],
                'items': [],
            }
            company_id = request.query_params.get('company_id')
            if company_id:
                payload['warehouses'] = list(
                    context.company_warehouses(company_id).filter(project__project_location__in=self.user_accessible.get_user_location()[1])
                    .order_by('name').values('id', 'code', 'name'))
                payload['categories'] = list(
                    ItemCategory.objects.filter(company__id=company_id, is_active=True)
                    .order_by('name').values('id', 'code', 'name'))
                # Only stock items can appear on a stock card; the dropdown is
                # searchable, so the whole active list is fine to send.
                payload['items'] = [
                    {'id': str(item['id']), 'code': item['sku'],
                     'name': f"{item['name']} ({item['sku']})"}
                    for item in Item.objects.filter(company__id=company_id, is_active=True)
                    .order_by('name').values('id', 'name', 'sku')
                ]
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
