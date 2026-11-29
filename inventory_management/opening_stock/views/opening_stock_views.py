import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from inventory_management.stock_adjustment.models import StockAdjustment
from inventory_management.stock_adjustment.models import StockAdjustment
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from inventory_management.opening_stock.utils.opening_stock_utils import OpeningStockUtils
from ..models import OpeningStock, OpeningStockLineItem
from inventory_management.opening_stock.serializers.opening_stock_serializers import (
    OpeningStockListSerializer, OpeningStockDetailSerializer,
)
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class OpeningStockViewSet(viewsets.ViewSet):
    """
    ViewSet for go-live Opening Stock load. Mounted at inventory-management/opening/opening-stock/.
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return OpeningStockUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('opening-stock', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils._utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('opening-stock', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'project': request.query_params.get('project'),
                'warehouse': request.query_params.get('warehouse'),
                'is_reversed': request.query_params.get('is_reversed'),
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'
            queryset = self.utils.fetch_openings(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    OpeningStockListSerializer(page, many=True).data)
            return Response({'results': OpeningStockListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('opening-stock', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': OpeningStockDetailSerializer(opening, context={'request': request}).data})

    @require_hrm_permission('opening-stock', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_opening(self, request):
        return self.utils.create_opening(request.data)

    @require_hrm_permission('opening-stock', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_opening(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_opening(opening, request.data)

    @require_hrm_permission('opening-stock', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_opening(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_opening(opening)
    
    @require_hrm_permission('opening-stock', 'update')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch opening stock lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('opening-stock', 'update')
    @action(detail=True, methods=['POST'], url_path='lines/add', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(opening, request.data)

    @require_hrm_permission('opening-stock', 'update')
    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(opening, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(opening, line, request.data)

    @require_hrm_permission('opening-stock', 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(opening, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(opening, line)

    @require_hrm_permission('opening-stock', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(opening)

    @require_hrm_permission('opening-stock', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(opening, request.data)

    @require_hrm_permission('opening-stock', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        opening, error = self.utils.get_opening(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(opening, request.data)
    
    @require_hrm_permission('opening-stock', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            opening = OpeningStock.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=opening,
                identifier_fields=build_identifier_fields(opening),
                label='Opening Stock',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except OpeningStock.DoesNotExist:
            return Response({'error': f'Opening Stock not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Opening Stock history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('opening-stock', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=OpeningStock,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Opening Stock model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('opening-stock', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            opening_stock_line_item = OpeningStockLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=opening_stock_line_item,
                identifier_fields=build_identifier_fields(opening_stock_line_item),
                label='Opening Stock Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except OpeningStockLineItem.DoesNotExist:
            return Response({'error': f'Opening Stock Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Opening Stock Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('opening-stock', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=OpeningStockLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Opening Stock Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
