import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from inventory_management.stock_adjustment.utils.physical_count_utils import PhysicalCountUtils
from inventory_management.stock_adjustment.serializers.physical_count_serializers import (
    PhysicalCountListSerializer, PhysicalCountDetailSerializer,
)
from ..models import PhysicalCount, PhysicalCountLineItem
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class PhysicalCountViewSet(viewsets.ViewSet):
    """
    ViewSet for Physical Count (count sheet → variance → spawn adjustment).
    Mounted at inventory-management/adjustment/physical-count/.
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return PhysicalCountUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @require_hrm_permission('physical-count', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('physical-count', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'warehouse': request.query_params.get('warehouse'),
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            queryset = self.utils.fetch_counts(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    PhysicalCountListSerializer(page, many=True).data)
            return Response({'results': PhysicalCountListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('physical-count', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        count, error = self.utils.get_count(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': PhysicalCountDetailSerializer(count).data})

    @require_hrm_permission('physical-count', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_count(self, request):
        return self.utils.create_count(request.data)

    @require_hrm_permission('physical-count', 'update')
    @action(detail=True, methods=['POST'], url_path='snapshot', permission_classes=[IsAuthenticated])
    def snapshot(self, request, pk=None):
        count, error = self.utils.get_count(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.snapshot(count)

    @require_hrm_permission('physical-count', 'create')
    @action(detail=True, methods=['POST'], url_path='generate-adjustment', permission_classes=[IsAuthenticated])
    def generate_adjustment(self, request, pk=None):
        count, error = self.utils.get_count(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.generate_adjustment(count, request.data)
    
    @require_hrm_permission('physical-count', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            count = PhysicalCount.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=count,
                identifier_fields=build_identifier_fields(count),
                label='Physical Count',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except PhysicalCount.DoesNotExist:
            return Response({'error': f'Physical Count not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Physical Count history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('physical-count', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=PhysicalCount,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Physical Count model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('physical-count', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            count = PhysicalCountLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=count,
                identifier_fields=build_identifier_fields(count),
                label='Physical Count Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except PhysicalCountLineItem.DoesNotExist:
            return Response({'error': f'Physical Count Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Physical Count Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('physical-count', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=PhysicalCountLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Physical Count Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
