import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from inventory_management.stock_adjustment.utils.stock_adjustment_utils import StockAdjustmentUtils
from inventory_management.stock_adjustment.serializers.stock_adjustment_serializers import (
    StockAdjustmentListSerializer, StockAdjustmentDetailSerializer,
)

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

    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils._utility_information(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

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
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'
            queryset = self.utils.fetch_adjustments(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    StockAdjustmentListSerializer(page, many=True).data)
            return Response({'results': StockAdjustmentListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data})

    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_adjustment(self, request):
        return self.utils.create_adjustment(request.data)

    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_adjustment(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_adjustment(adjustment, request.data)

    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_adjustment(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_adjustment(adjustment)
    
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch stock adjustment lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['POST'], url_path='lines/add', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(adjustment, request.data)

    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(adjustment, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(adjustment, line, request.data)

    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(adjustment, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(adjustment, line)

    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(adjustment)

    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(adjustment, request.data)

    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        adjustment, error = self.utils.get_adjustment(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(adjustment, request.data)
