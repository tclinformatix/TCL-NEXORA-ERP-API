from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ...models import ItemSubCategory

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

class ItemSubCategoryViewSet(viewsets.ViewSet):
    """ViewSet for Item Sub-Category operations"""
    
    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @action(detail=False, methods=['GET'], url_path='fetch-subcategories', permission_classes=[IsAuthenticated])
    def fetch_subcategories(self, request):
        """Fetch all item sub-categories for the user's company"""
        try:
            company = self.inventory_utils._get_company()
            data = self.inventory_utils.get_subcategories(company)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching item sub-categories", exc_info=True)
            return Response(
                {'error': f"Error fetching item sub-categories: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'create')
    @action(detail=False, methods=['POST'], url_path='create-subcategory', permission_classes=[IsAuthenticated])
    def create_subcategory(self, request):
        """Create a new item sub-category"""
        try:
            result = self.inventory_utils.create_subcategory(request.data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Validation error: {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error("Error creating item sub-category", exc_info=True)
            return Response(
                {'error': f"Error creating item sub-category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-subcategory', permission_classes=[IsAuthenticated])
    def update_subcategory(self, request, pk):
        """Update an item sub-category"""
        try:
            subcategory = ItemSubCategory.objects.select_related('category', 'category__company').get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure sub-category belongs to user's company
            if subcategory.category.company != company:
                return Response(
                    {'error': "Item sub-category not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_updated, message, data = self.inventory_utils.update_subcategory(
                subcategory=subcategory,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except ItemSubCategory.DoesNotExist:
            return Response(
                {'error': f"Item sub-category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error updating item sub-category with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating item sub-category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-subcategory', permission_classes=[IsAuthenticated])
    def delete_subcategory(self, request, pk):
        """Delete an item sub-category"""
        try:
            subcategory = ItemSubCategory.objects.select_related('category__company').get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure sub-category belongs to user's company
            if subcategory.category.company != company:
                return Response(
                    {'error': "Item sub-category not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_deleted, message = self.inventory_utils.delete_subcategory(subcategory)
            
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except ItemSubCategory.DoesNotExist:
            return Response(
                {'error': f"Item sub-category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this sub-category. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting item sub-category with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting item sub-category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )