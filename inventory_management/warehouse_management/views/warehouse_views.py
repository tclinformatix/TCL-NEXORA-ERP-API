from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError
from django.db.models import ProtectedError
import logging

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from ..utils.warehouse_utils import WarehouseUtils
from ..serializers import WarehouseDetailSerializer
from ..models import Warehouse
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class WarehouseViewSet(viewsets.ViewSet):

    @property
    def warehouse_utils(self):
        return WarehouseUtils(self.request)

    @require_hrm_permission('warehouse-management', 'view') 
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.warehouse_utils._warehouse_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching warehouse utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching warehouse utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('warehouse-management', 'view') 
    @action(detail=False, methods=['GET'], url_path='fetch-warehouses', permission_classes=[IsAuthenticated])
    def fetch_warehouses(self, request):
        try:
            data = self.warehouse_utils.get_warehouses()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching warehouses", exc_info=True)
            return Response(
                {'error': f"Error fetching warehouses: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('warehouse-management', 'create') 
    @action(detail=False, methods=['POST'], url_path='create-warehouse', permission_classes=[IsAuthenticated])
    def create_warehouse(self, request):
        try:
            data = self.warehouse_utils.create_warehouse(request.data)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': f"Validation error: {flatten_error(e)}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error creating warehouse", exc_info=True)
            return Response(
                {'error': f"Error creating warehouse: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('warehouse-management', 'update') 
    @action(detail=True, methods=['PATCH'], url_path='update-warehouse', permission_classes=[IsAuthenticated])
    def update_warehouse(self, request, pk=None):
        try:
            warehouse = Warehouse.objects.select_related('project', 'cost_center').get(id=pk)
            is_updated, message, data = self.warehouse_utils.update_warehouse(
                warehouse=warehouse,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Warehouse.DoesNotExist:
            return Response({'error': f"Warehouse not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating warehouse with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating warehouse: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('warehouse-management', 'view') 
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_warehouse_detail(self, request, pk=None):
        try:
            warehouse = Warehouse.objects.select_related('project', 'cost_center').get(id=pk)
            serializer = WarehouseDetailSerializer(warehouse)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        except Warehouse.DoesNotExist:
            return Response({'error': f"Warehouse not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching warehouse detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching warehouse detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @require_hrm_permission('warehouse-management', 'delete') 
    @action(detail=True, methods=['DELETE'], url_path='delete-warehouse', permission_classes=[IsAuthenticated])
    def delete_warehouse(self, request, pk=None):
        try:
            warehouse = Warehouse.objects.get(id=pk)
            is_deleted, message = self.warehouse_utils.delete_warehouse(warehouse)
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Warehouse.DoesNotExist:
            return Response({'error': f"Warehouse not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this warehouse. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting warehouse with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting warehouse: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @require_hrm_permission('warehouse-management', 'protected') 
    @action(detail=True, methods=['PATCH'], url_path='toggle-status', permission_classes=[IsAuthenticated])
    def toggle_status(self, request, pk=None):
        try:
            warehouse = Warehouse.objects.get(id=pk)
            is_toggled, message = self.warehouse_utils.toggle_warehouse_status(warehouse)
            if is_toggled:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Warehouse.DoesNotExist:
            return Response({'error': f"Warehouse not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error toggling warehouse status with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error toggling warehouse status: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @require_hrm_permission('warehouse-management', 'audit-view') 
    @action(detail=True, methods=['GET'], url_path='get-warehouse-history', permission_classes=[IsAuthenticated])
    def get_warehouse_history(self, request, pk=None):
        try:
            warehouse = Warehouse.objects.select_related('project', 'cost_center').get(id=pk)
            audit_history = get_object_audit_history(
                obj=warehouse,
                identifier_fields=build_identifier_fields(warehouse),
                label='Warehouse',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except Warehouse.DoesNotExist:
            return Response({'error': f"Warehouse not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching warehouse history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching warehouse history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching warehouse history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('warehouse-management', 'audit-view-model') 
    @action(detail=False, methods=['GET'], url_path='get-warehouse-model-history', permission_classes=[IsAuthenticated])
    def get_warehouse_model_history(self, request):
        try:
            history = get_model_class_history(model_class=Warehouse,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching warehouse model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching warehouse model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching warehouse model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
