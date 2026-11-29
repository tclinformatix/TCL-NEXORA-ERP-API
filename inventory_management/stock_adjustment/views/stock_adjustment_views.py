import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from inventory_management.opening_stock.models import OpeningStockLineItem
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from inventory_management.stock_adjustment.utils.stock_adjustment_utils import StockAdjustmentUtils
from inventory_management.stock_adjustment.serializers.stock_adjustment_serializers import (
    StockAdjustmentListSerializer, StockAdjustmentDetailSerializer,
)
from ..models import StockAdjustment,StockAdjustmentLineItem
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class StockAdjustmentViewSet(viewsets.ViewSet):
    """
    ViewSet for manual Stock Adjustment (write-on / write-off, incl. count variance).
    Mounted at inventory-management/adjustment/stock-adjustment/.
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return StockAdjustmentUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('stock-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils._utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-adjustment', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'warehouse': request.query_params.get('warehouse'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'is_reversed': request.query_params.get('is_reversed'),
                'reason_code': request.query_params.get('reason_code'),
                'is_loss': request.query_params.get('is_loss'),
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'
            if 'is_loss' in params:
                params['is_loss'] = params['is_loss'].lower() == 'true'
            queryset = self.utils.fetch_adjustments(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    StockAdjustmentListSerializer(page, many=True).data)
            return Response({'results': StockAdjustmentListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('stock-adjustment', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data})

    @require_hrm_permission('stock-adjustment', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_adjustment(self, request):
        return self.utils.create_adjustment(request.data)

    @require_hrm_permission('stock-adjustment', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_adjustment(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_adjustment(adjustment, request.data)

    @require_hrm_permission('stock-adjustment', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_adjustment(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_adjustment(adjustment)
    
    @require_hrm_permission('stock-adjustment', 'update')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch stock adjustment lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-adjustment', 'update')
    @action(detail=True, methods=['POST'], url_path='lines/add', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(adjustment, request.data)

    @require_hrm_permission('stock-adjustment', 'update')
    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(adjustment, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(adjustment, line, request.data)

    @require_hrm_permission('stock-adjustment', 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(adjustment, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(adjustment, line)

    @require_hrm_permission('stock-adjustment', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(adjustment)

    @require_hrm_permission('stock-adjustment', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(adjustment, request.data)

    @require_hrm_permission('stock-adjustment', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(adjustment, request.data)
    
    @require_hrm_permission('stock-adjustment', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            adjustment = StockAdjustment.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=adjustment,
                identifier_fields=build_identifier_fields(adjustment),
                label='Stock Adjustment',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except StockAdjustment.DoesNotExist:
            return Response({'error': f'Stock Adjustment not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Stock Adjustment history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-adjustment', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=StockAdjustment,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Stock Adjustment model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-adjustment', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            stock_adjustment_line_item = StockAdjustmentLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=stock_adjustment_line_item,
                identifier_fields=build_identifier_fields(stock_adjustment_line_item),
                label='Stock Adjustment Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except StockAdjustmentLineItem.DoesNotExist:
            return Response({'error': f'Stock Adjustment Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Stock Adjustment Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-adjustment', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=StockAdjustmentLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Stock Adjustment Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
