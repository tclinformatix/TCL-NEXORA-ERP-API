import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from inventory_management.stock_adjustment.models import StockAdjustmentLineItem
from requisition_management.pagination import CustomPageNumberPagination

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error

from inventory_management.stock_transfer.models import StockTransfer,StockTransferLineItem
from inventory_management.stock_transfer.utils.stock_transfer_utils import StockTransferUtils
from inventory_management.stock_transfer.serializers.stock_transfer_serializers import (
    StockTransferListSerializer, StockTransferDetailSerializer,
)
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class StockTransferViewSet(viewsets.ViewSet):
    """
    ViewSet for Inter-Warehouse Stock Transfer.

    Endpoints (mounted at inventory-management/transfer/stock-transfer/):
        GET    /utils/                         – utility info (statuses, warehouses)
        GET    /fetch/                         – list transfers (filterable)
        GET    /{id}/detail/                   – full detail
        POST   /create/                        – create DRAFT
        PATCH  /{id}/update/                   – update DRAFT header
        DELETE /{id}/delete/                   – delete DRAFT
        POST   /{id}/lines/add/                – add line
        PATCH  /{id}/lines/{line_id}/update/   – update line
        DELETE /{id}/lines/{line_id}/delete/   – remove line
        POST   /{id}/submit-approval/          – DRAFT → PENDING_APPROVAL (signatory)
        POST   /{id}/reject/                   – reject (DRAFT | PENDING_APPROVAL)
        POST   /{id}/reverse/                  – reverse an APPROVED transfer
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return StockTransferUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('stock-transfer', 'view') 
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils._utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('Stock Transfer utils failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-transfer', 'view') 
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'source_warehouse': request.query_params.get('source_warehouse'),
                'destination_warehouse': request.query_params.get('destination_warehouse'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'is_reversed': request.query_params.get('is_reversed'),
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'

            queryset = self.utils.fetch_transfers(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    StockTransferListSerializer(page, many=True).data)
            return Response({'results': StockTransferListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch stock transfers failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('stock-transfer', 'update') 
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch stock lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-transfer', 'view') 
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': StockTransferDetailSerializer(transfer,context={'request':request}).data})

    @require_hrm_permission('stock-transfer', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_transfer(self, request):
        return self.utils.create_transfer(request.data)

    @require_hrm_permission('stock-transfer', 'create')
    @action(detail=False, methods=['POST'], url_path='create-from-requisition', permission_classes=[IsAuthenticated])
    def create_from_requisition(self, request):
        return self.utils.create_from_requisition(request.data)

    @require_hrm_permission('stock-transfer', 'view')
    @action(detail=False, methods=['GET'], url_path='by-requisition', permission_classes=[IsAuthenticated])
    def by_requisition(self, request):
        requisition_id = request.query_params.get('requisition_id')
        if not requisition_id:
            return Response({'error': 'requisition_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        return Response({'data': self.utils.transfers_for_requisition(requisition_id)},
                        status=STATUS.HTTP_200_OK)

    @require_hrm_permission('stock-transfer', 'update') 
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_transfer(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_transfer(transfer, request.data)

    @require_hrm_permission('stock-transfer', 'delete') 
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_transfer(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_transfer(transfer)

    @require_hrm_permission('stock-transfer', 'update') 
    @action(detail=True, methods=['POST'], url_path='lines/add', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(transfer, request.data)

    @require_hrm_permission('stock-transfer', 'update') 
    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(transfer, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(transfer, line, request.data)

    @require_hrm_permission('stock-transfer', 'update') 
    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(transfer, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(transfer, line)

    @require_hrm_permission('stock-transfer', 'submit') 
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(transfer)

    @require_hrm_permission('stock-transfer', 'protected') 
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(transfer, request.data)

    @require_hrm_permission('stock-transfer', 'reverse') 
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        transfer, error = self.utils.get_transfer(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(transfer, request.data)

    @require_hrm_permission('stock-transfer', 'audit-view') 
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            transfer = StockTransfer.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=transfer,
                identifier_fields=build_identifier_fields(transfer),
                label='Stock Transfer',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except StockTransfer.DoesNotExist:
            return Response({'error': f'Stock Transfer not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Stock Transfer history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-transfer', 'audit-view-model') 
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=StockTransfer,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Stock Transfer model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-transfer', 'audit-view') 
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            stock_transfer_line_item = StockTransferLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=stock_transfer_line_item,
                identifier_fields=build_identifier_fields(stock_transfer_line_item),
                label='Stock Transfer Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except StockTransferLineItem.DoesNotExist:
            return Response({'error': f'Stock Transfer Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Stock Transfer Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('stock-transfer', 'audit-view-model') 
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=StockTransferLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Stock Transfer Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
