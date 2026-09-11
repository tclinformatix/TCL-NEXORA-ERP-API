from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.utils.line_item_utils import LineItemUtils
from requisition_management.serializers.line_item_serializers import LineItemListSerializer, LineItemDetailSerializer
from requisition_management.pagination import CustomPageNumberPagination
from audit.utils import get_model_class_history
from ..requisition_summary.utils.daily_requisition_summary_line_item_utils import DailyRequisitionSummaryLineItemUtils
import logging

logger = logging.getLogger(__name__)


def _flatten_validation_error(e):
    """Flatten validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    if hasattr(e, "detail"):
        if isinstance(e.detail, dict):
            parts = []
            for field, msgs in e.detail.items():
                if isinstance(msgs, list):
                    joined = "; ".join(str(m) for m in msgs)
                else:
                    joined = str(msgs)
                parts.append(f"{field}: {joined}")
            return " | ".join(parts)
        return str(e.detail)
    return str(e)


class LineItemViewSet(viewsets.ViewSet):
    """ViewSet for Requisition Line Item CRUD operations"""
    
    pagination_class = CustomPageNumberPagination
    
    @property
    def line_item_utils(self):
        return LineItemUtils(self.request)
    
    @property
    def _summary_utils(self):
        return DailyRequisitionSummaryLineItemUtils(self.request)
    
    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-line-items', permission_classes=[IsAuthenticated])
    def fetch_line_items(self, request):
        """
        Fetch all line items with filters and pagination.
        
        Query Parameters:
            - requisition: Filter by requisition ID
            - item: Filter by item ID
            - item_type: Filter by item type (comma-separated)
            - order_status: Filter by order status
            - receive_status: Filter by receive status
            - project_work: Filter by project work ID
            - search: Search in item name, specification, remarks
            - page: Page number
            - page_size: Items per page (max 100)
        """
        try:
            params = {
                'requisition': request.query_params.get('requisition'),
                'item': request.query_params.get('item'),
                'item_type': request.query_params.get('item_type'),
                'order_status': request.query_params.get('order_status'),
                'receive_status': request.query_params.get('receive_status'),
                'project_work': request.query_params.get('project_work'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            params = {k: v for k, v in params.items() if v is not None}
            
            queryset = self.line_item_utils.fetch_line_items(params=params)
            
            # Paginate
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = LineItemListSerializer(page, many=True)
                return self.paginator.get_paginated_response(serializer.data)
            
            serializer = LineItemListSerializer(queryset, many=True)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching line items: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='by-requisition/(?P<requisition_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_line_items_by_requisition(self, request, requisition_id=None):
        """Get all line items for a specific requisition"""
        try:
            data = self.line_item_utils.get_line_items_by_requisition(requisition_id=requisition_id)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching line items for requisition: {requisition_id}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='get-line-item', permission_classes=[IsAuthenticated])
    def get_line_item_detail(self, request, pk=None):
        """Get detailed information about a specific line item"""
        try:
            data = self.line_item_utils.get_line_item_detail(line_item_id=pk)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching line item: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'create')
    @action(detail=False, methods=['POST'], url_path='create-line-item', permission_classes=[IsAuthenticated])
    def create_line_item(self, request):
        """
        Create a new line item.
        
        Request Body:
            - requisition: UUID of the requisition
            - requisition_item: UUID of the item
            - requisition_item_type: Item type (BUDGETED_BOQ_ITEMS or GENERAL_ITEMS)
            - requisition_quantity: Quantity
            - unit: UUID of the unit
            - unit_price: Unit price (optional, default 0)
            - project_work: Project work ID (optional)
            - requisition_remarks: Remarks (optional)
            - specification: Specification (optional)
        """
        try:
            payload = request.data.copy()
            data, warnings = self.line_item_utils.create_line_item(payload)
            
            response_data = {'data': data}
            if warnings:
                response_data['warnings'] = warnings
            
            return Response(response_data, status=STATUS.HTTP_201_CREATED)
            
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error creating line item: {message}", exc_info=True)
            return Response(
                {'error': f"Error creating line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-line-item', permission_classes=[IsAuthenticated])
    def update_line_item(self, request, pk=None):
        """Update an existing line item"""
        try:
            line_item = RequisitionLineItem.objects.select_related(
                'requisition', 'requisition_item', 'unit', 'project_work'
            ).get(id=pk)
            
            payload = request.data.copy()
            success, message, data, warnings = self.line_item_utils.update_line_item(line_item, payload)
            
            if success:
                response_data = {'message': message, 'data': data}
                if warnings:
                    response_data['warnings'] = warnings
                return Response(response_data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except RequisitionLineItem.DoesNotExist:
            return Response(
                {'error': f"Line item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating line item: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error updating line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-line-item', permission_classes=[IsAuthenticated])
    def delete_line_item(self, request, pk=None):
        """Delete a line item"""
        try:
            line_item = RequisitionLineItem.objects.select_related('requisition').get(id=pk)
            success, message = self.line_item_utils.delete_line_item(line_item)
            
            if success:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except RequisitionLineItem.DoesNotExist:
            return Response(
                {'error': f"Line item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete line item. It has protected references."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting line item: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'create')
    @action(detail=False, methods=['POST'], url_path='bulk-create', permission_classes=[IsAuthenticated])
    def bulk_create_line_items(self, request):
        """
        Bulk create line items.
        
        Request Body:
            - requisition: UUID of the requisition
            - items: List of item objects
                - requisition_item: UUID
                - requisition_quantity: Decimal
                - unit: UUID
                - unit_price: Decimal (optional)
                - requisition_item_type: String (optional)
                - project_work: String (optional)
                - requisition_remarks: String (optional)
                - specification: String (optional)
        """
        try:
            payload = request.data.copy()
            success, message, data, warnings = self.line_item_utils.bulk_create_line_items(payload)
            
            if success:
                response_data = {
                    'message': message,
                    'data': data
                }
                if warnings:
                    response_data['warnings'] = warnings
                return Response(response_data, status=STATUS.HTTP_201_CREATED)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error bulk creating line items: {message}", exc_info=True)
            return Response(
                {'error': f"Error bulk creating line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'delete')
    @action(detail=False, methods=['POST'], url_path='bulk-delete', permission_classes=[IsAuthenticated])
    def bulk_delete_line_items(self, request):
        """
        Bulk delete line items.
        
        Request Body:
            - requisition: UUID of the requisition
            - line_item_ids: List of line item UUIDs to delete
        """
        try:
            payload = request.data.copy()
            success, message, deleted_count = self.line_item_utils.bulk_delete_line_items(payload)
            
            if success:
                return Response({
                    'message': message,
                    'deleted_count': deleted_count
                }, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error bulk deleting line items: {message}", exc_info=True)
            return Response(
                {'error': f"Error bulk deleting line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-item-history', permission_classes=[IsAuthenticated])
    def get_line_item_history(self, request, pk=None):
        """Get change history for a specific line item"""
        try:
            data = self.line_item_utils.get_line_item_history(line_item_id=pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching line item history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching line item history: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'audit-view-model') 
    @action(detail=True, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_requisition_line_item_model_history(self,request):
        try:
            requisition_line_item_model_history = get_model_class_history(model_class=RequisitionLineItem,request=request)
            return Response(requisition_line_item_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Requisition line item model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Requisition line item model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Requisition line item model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='available-items', permission_classes=[IsAuthenticated])
    def get_available_items(self, request):
        """
        Get available items for creating line items.
        Optionally includes budget info if project_work is specified.
        
        Query Parameters:
            - project_work: Project work ID (optional)
        """
        try:
            project_work_id = request.query_params.get('project_work')
            data = self.line_item_utils.get_items_for_requisition(project_work_id=project_work_id)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching available items: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching available items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('daily-site-requisitions', 'create')
    @action(detail=False, methods=["POST"], url_path="add-to-today", permission_classes=[IsAuthenticated])
    def add_to_today_summary(self, request):
        try:
            data = self._summary_utils.add_to_today_summary()
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding line item to today's summary: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'create')
    @action(detail=False, methods=["POST"], url_path="add-multiple-to-today", permission_classes=[IsAuthenticated])
    def add_multiple_to_today_summary(self, request):
        try:
            data = self._summary_utils.add_multiple_to_today_summary()
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding multiple line items to today's summary: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)