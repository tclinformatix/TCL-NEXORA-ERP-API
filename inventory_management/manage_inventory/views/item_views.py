from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ...models import Item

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


class ItemViewSet(viewsets.ViewSet):
    """ViewSet for Item operations"""
    
    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @action(detail=False, methods=['GET'], url_path='fetch-items', permission_classes=[IsAuthenticated])
    def fetch_items(self, request):
        """Fetch all items for the user's company"""
        try:
            company = self.inventory_utils._get_company()
            data = self.inventory_utils.get_items(company)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching items", exc_info=True)
            return Response(
                {'error': f"Error fetching items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['GET'], url_path='fetch-item-detail', permission_classes=[IsAuthenticated])
    def fetch_item_detail(self, request, pk):
        """Fetch detailed information for a single item"""
        try:
            item = Item.objects.select_related(
                'company', 'sub_category', 'sub_category__category',
                'base_uom', 'purchase_uom', 'sale_uom'
            ).get(id=pk)
            
            company = self.inventory_utils._get_company()
            
            # Ensure item belongs to user's company
            if item.company != company:
                return Response(
                    {'error': "Item not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            data = self.inventory_utils.get_item_detail(item)
            return Response(data, status=STATUS.HTTP_200_OK)
        
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error fetching item detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching item detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'create')
    @action(detail=False, methods=['POST'], url_path='create-item', permission_classes=[IsAuthenticated])
    def create_item(self, request):
        """Create a new item"""
        try:
            company = self.inventory_utils._get_company()
            data = request.data.copy()
            data['company'] = str(company.id)
            
            result = self.inventory_utils.create_item(data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Validation error: {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error("Error creating item", exc_info=True)
            return Response(
                {'error': f"Error creating item: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-item', permission_classes=[IsAuthenticated])
    def update_item(self, request, pk):
        """Update an item"""
        try:
            item = Item.objects.select_related('company', 'sub_category').get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure item belongs to user's company
            if item.company != company:
                return Response(
                    {'error': "Item not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_updated, message, data = self.inventory_utils.update_item(
                item=item,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error updating item with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating item: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-item', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk):
        """Delete (deactivate) an item"""
        try:
            item = Item.objects.get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure item belongs to user's company
            if item.company != company:
                return Response(
                    {'error': "Item not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_deleted, message = self.inventory_utils.delete_item(item)
            
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error deleting item with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting item: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'update')
    @action(detail=True, methods=['PATCH'], url_path='toggle-status', permission_classes=[IsAuthenticated])
    def toggle_status(self, request, pk):
        """Toggle item active status"""
        try:
            item = Item.objects.get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure item belongs to user's company
            if item.company != company:
                return Response(
                    {'error': "Item not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            is_toggled, message = self.inventory_utils.toggle_item_status(item)
            
            if is_toggled:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error toggling item status with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error toggling item status: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'update')
    @action(detail=False, methods=['POST'], url_path='bulk-activate', permission_classes=[IsAuthenticated])
    def bulk_activate(self, request):
        """Bulk activate items"""
        try:
            item_ids = request.data.get('item_ids', [])
            if not item_ids:
                return Response(
                    {'error': "No item IDs provided."},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_activated, message = self.inventory_utils.bulk_activate_items(item_ids)
            
            if is_activated:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            logger.error("Error bulk activating items", exc_info=True)
            return Response(
                {'error': f"Error bulk activating items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'update')
    @action(detail=False, methods=['POST'], url_path='bulk-deactivate', permission_classes=[IsAuthenticated])
    def bulk_deactivate(self, request):
        """Bulk deactivate items"""
        try:
            item_ids = request.data.get('item_ids', [])
            if not item_ids:
                return Response(
                    {'error': "No item IDs provided."},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_deactivated, message = self.inventory_utils.bulk_deactivate_items(item_ids)
            
            if is_deactivated:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            logger.error("Error bulk deactivating items", exc_info=True)
            return Response(
                {'error': f"Error bulk deactivating items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('inventory', 'create')
    @action(detail=True, methods=['POST'], url_path='clone-item', permission_classes=[IsAuthenticated])
    def clone_item(self, request, pk):
        """Clone an existing item"""
        try:
            item = Item.objects.get(id=pk)
            company = self.inventory_utils._get_company()
            
            # Ensure item belongs to user's company
            if item.company != company:
                return Response(
                    {'error': "Item not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )
            
            new_sku = request.data.get('new_sku')
            new_name = request.data.get('new_name')
            
            if not new_sku:
                return Response(
                    {'error': "New SKU is required for cloning."},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_cloned, message, data = self.inventory_utils.clone_item(item, new_sku, new_name)
            
            if is_cloned:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_201_CREATED)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error cloning item with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error cloning item: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    
