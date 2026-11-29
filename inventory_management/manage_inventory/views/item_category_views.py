from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError
from django.db.models import ProtectedError

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ..serializers import ItemCategoryDetailSerializer
from ...models import ItemCategory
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

class ItemCategoryViewSet(viewsets.ViewSet):
    """ViewSet for Item Category operations"""
    
    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @require_hrm_permission('item-category', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils._item_category_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching item category utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching item category utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-category', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-categories', permission_classes=[IsAuthenticated])
    def fetch_categories(self, request):
        try:
            data = self.inventory_utils.get_categories()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching item categories", exc_info=True)
            return Response(
                {'error': f"Error fetching item categories: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-category', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-sub-categories', permission_classes=[IsAuthenticated])
    def fetch_sub_categories(self, request):
        try:
            data = self.inventory_utils.get_subcategories()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching item sub categories", exc_info=True)
            return Response(
                {'error': f"Error fetching item sub categories: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-category', 'view') 
    @action(detail=False, methods=['GET'], url_path='fetch-items', permission_classes=[IsAuthenticated])
    def fetch_items(self, request):
        try:
            data = self.inventory_utils.get_items()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching items", exc_info=True)
            return Response(
                {'error': f"Error fetching items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('item-category', 'create')
    @action(detail=False, methods=['POST'], url_path='create-category', permission_classes=[IsAuthenticated])
    def create_category(self, request):
        try:
            data = request.data            
            result = self.inventory_utils.create_category(data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Validation error: {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error("Error creating item category", exc_info=True)
            return Response(
                {'error': f"Error creating item category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-category', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update-category', permission_classes=[IsAuthenticated])
    def update_category(self, request, pk):
        try:
            category = ItemCategory.objects.select_related('company', 'parent').get(id=pk)
            is_updated, message, data = self.inventory_utils.update_category(
                category=category,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except ItemCategory.DoesNotExist:
            return Response(
                {'error': f"Item category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error updating item category with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating item category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-category', 'view')
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_category_detail(self, request, pk=None):
        try:
            category = ItemCategory.objects.select_related(
                'company', 'parent',
                'inventory_account', 'cogs_account', 'adjustment_account',
                'wip_account', 'direct_cost_account', 'sales_revenue_account',
                'sales_return_account', 'sales_discount_account',
            ).get(id=pk)
            serializer = ItemCategoryDetailSerializer(category)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        except ItemCategory.DoesNotExist:
            return Response(
                {'error': f"Item category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error fetching item category detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching item category detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-category', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-category', permission_classes=[IsAuthenticated])
    def delete_category(self, request, pk):
        try:
            category = ItemCategory.objects.get(id=pk)            
            is_deleted, message = self.inventory_utils.delete_category(category)
            
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except ItemCategory.DoesNotExist:
            return Response(
                {'error': f"Item category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this category. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting item category with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting item category: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('item-category', 'update')
    @action(detail=True, methods=['PATCH'], url_path='toggle-status', permission_classes=[IsAuthenticated])
    def toggle_status(self, request, pk):
        """Toggle category active status"""
        try:
            category = ItemCategory.objects.get(id=pk)
            is_toggled, message = self.inventory_utils.toggle_category_status(category)
            
            if is_toggled:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except ItemCategory.DoesNotExist:
            return Response(
                {'error': f"Item category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error toggling category status with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error toggling category status: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-category', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-item-category-history", permission_classes=[IsAuthenticated])
    def get_item_category_history(self, request, pk=None):
        try:
            category = ItemCategory.objects.select_related(
                'company',
                'parent',
                'inventory_account',
                'cogs_account',
                'adjustment_account',
                'wip_account',
                'direct_cost_account',
            ).get(id=pk)
            audit_history = get_object_audit_history(
                obj=category,
                identifier_fields=build_identifier_fields(category),
                label='Item Category',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except ItemCategory.DoesNotExist:
            return Response(
                {'error': f"Item category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item Category history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item Category history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item Category history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-category', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-item-category-model-history", permission_classes=[IsAuthenticated])
    def get_item_category_model_history(self, request):
        try:
            history = get_model_class_history(model_class=ItemCategory,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item Category model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item Category model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item Category model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )