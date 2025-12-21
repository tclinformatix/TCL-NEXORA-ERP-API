from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ...models import UnitOfMeasure

import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e: ValidationError) -> str:
    """Flatten Django validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)

class UnitOfMeasureViewSet(viewsets.ViewSet):
    """ViewSet for Unit of Measure operations"""
    
    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @require_hrm_permission('inventory-uom', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-uoms', permission_classes=[IsAuthenticated])
    def fetch_uoms(self, request):
        """Fetch all units of measure for the user's company"""
        try:
            company = self.inventory_utils._get_company()
            data = self.inventory_utils.get_uoms(company)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching units of measure", exc_info=True)
            return Response(
                {'error': f"Error fetching units of measure: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory-uom', 'create')
    @action(detail=False, methods=['POST'], url_path='create-uom', permission_classes=[IsAuthenticated])
    def create_uom(self, request):
        """Create a new unit of measure"""
        try:
            company = self.inventory_utils._get_company()
            data = request.data.copy()
            data['company'] = str(company.id)
            
            result = self.inventory_utils.create_uom(data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Validation error: {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error("Error creating unit of measure", exc_info=True)
            return Response(
                {'error': f"Error creating unit of measure: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory-uom', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-uom', permission_classes=[IsAuthenticated])
    def update_uom(self, request, pk):
        """Update a unit of measure"""
        try:
            uom = UnitOfMeasure.objects.select_related('company').get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure UOM belongs to user's company
            if uom.company != company:
                return Response(
                    {'error': "Unit of measure not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_updated, message, data = self.inventory_utils.update_uom(
                uom=uom,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except UnitOfMeasure.DoesNotExist:
            return Response(
                {'error': f"Unit of measure not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error updating unit of measure with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating unit of measure: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory-uom', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-uom', permission_classes=[IsAuthenticated])
    def delete_uom(self, request, pk):
        """Delete a unit of measure"""
        try:
            uom = UnitOfMeasure.objects.get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure UOM belongs to user's company
            if uom.company != company:
                return Response(
                    {'error': "Unit of measure not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_deleted, message = self.inventory_utils.delete_uom(uom)
            
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except UnitOfMeasure.DoesNotExist:
            return Response(
                {'error': f"Unit of measure not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this unit of measure. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting unit of measure with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting unit of measure: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )