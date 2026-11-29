from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ...models import Item, ItemSupplier
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
import logging
from django.db import DatabaseError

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
    
    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils._item_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching items utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching items utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item', 'view')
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
    
    # ── Lookups for Nexora AI ────────────────────────────────────────────
    #
    # Compact, and tighter on company scope than `fetch-items`. See
    # `InventoryUtils.search_items` / `.item_rate_history` for why these exist
    # alongside the table endpoints rather than reusing them.

    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='search', permission_classes=[IsAuthenticated])
    def search(self, request):
        try:
            return Response(self.inventory_utils.search_items(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error searching items", exc_info=True)
            return Response(
                {'error': f"Error searching items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item', 'view')
    @action(detail=True, methods=['GET'], url_path='rate-history', permission_classes=[IsAuthenticated])
    def rate_history(self, request, pk=None):
        """`pk` is the SKU here, not the id — it is what a budget row carries."""
        try:
            return Response(self.inventory_utils.item_rate_history(pk), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error reading item rate history", exc_info=True)
            return Response(
                {'error': f"Error reading rate history: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item', 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-item-detail', permission_classes=[IsAuthenticated])
    def fetch_item_detail(self, request, pk):
        try:
            item = Item.objects.select_related(
                'company', 'sub_category', 'sub_category__category',
                'base_uom', 'purchase_uom', 'sale_uom'
            ).get(id=pk)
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
    
    @require_hrm_permission('item', 'create')
    @action(detail=False, methods=['POST'], url_path='create-item', permission_classes=[IsAuthenticated])
    def create_item(self, request):
        """Create a new item"""
        try:
            data = request.data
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
    
    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-item', permission_classes=[IsAuthenticated])
    def update_item(self, request, pk):
        """Update an item"""
        try:
            item = Item.objects.select_related('company', 'sub_category').get(id=pk) 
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
    
    @require_hrm_permission('item', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-item', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk):
        """Delete (deactivate) an item"""
        try:
            item = Item.objects.get(id=pk)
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
    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['PATCH'], url_path='toggle-status', permission_classes=[IsAuthenticated])
    def toggle_status(self, request, pk):
        """Toggle item active status"""
        try:
            item = Item.objects.get(id=pk)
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
    
    @require_hrm_permission('item', 'update')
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
    
    @require_hrm_permission('item', 'update')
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
    
    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['POST'], url_path='clone-item', permission_classes=[IsAuthenticated])
    def clone_item(self, request, pk):
        """Clone an existing item"""
        try:
            item = Item.objects.get(id=pk)
            new_name = request.data.get('new_name')

            # SKU is auto-generated by the model (next sequence under the same sub-category).
            is_cloned, message, data = self.inventory_utils.clone_item(item, new_name)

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

    # ------------------------------------------------------------------
    # Item ↔ Supplier links
    # ------------------------------------------------------------------

    def _get_company_item(self, pk):
        """Fetch an item scoped to the requesting user's company, or None."""
        item = Item.objects.get(id=pk)
        return item

    def _get_company_link(self, item, link_id):
        """Fetch an ItemSupplier link that belongs to the given item, or None."""
        return ItemSupplier.objects.filter(id=link_id, item=item).select_related('supplier', 'item').first()

    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['GET'], url_path='suppliers', permission_classes=[IsAuthenticated])
    def fetch_suppliers(self, request, pk):
        """List the suppliers linked to an item"""
        try:
            item = self._get_company_item(pk)
            if item is None:
                return Response({'error': "Item not found or does not belong to your company."}, status=STATUS.HTTP_404_NOT_FOUND)
            return Response(self.inventory_utils.get_item_suppliers(item), status=STATUS.HTTP_200_OK)
        except Item.DoesNotExist:
            return Response({'error': f"Item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching item suppliers for ID: {pk}", exc_info=True)
            return Response({'error': f"Error fetching item suppliers: {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['POST'], url_path='add-supplier', permission_classes=[IsAuthenticated])
    def add_supplier(self, request, pk):
        """Link a supplier to an item"""
        try:
            item = self._get_company_item(pk)
            if item is None:
                return Response({'error': "Item not found or does not belong to your company."}, status=STATUS.HTTP_404_NOT_FOUND)

            data = request.data.copy()
            data['item'] = str(item.id)
            result = self.inventory_utils.add_item_supplier(data,item)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except Item.DoesNotExist:
            return Response({'error': f"Item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            return Response({'error': f"Validation error: {_flatten_django_validation_error(e)}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding supplier to item ID: {pk}", exc_info=True)
            return Response({'error': f"Error adding supplier: {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-supplier', permission_classes=[IsAuthenticated])
    def update_supplier(self, request, pk):
        """Update an item-supplier link (pass link_id in the body)"""
        try:
            item = self._get_company_item(pk)
            if item is None:
                return Response({'error': "Item not found or does not belong to your company."}, status=STATUS.HTTP_404_NOT_FOUND)

            link = self._get_company_link(item, request.data.get('link_id'))
            if link is None:
                return Response({'error': "Supplier link not found for this item."}, status=STATUS.HTTP_404_NOT_FOUND)

            is_updated, message, data = self.inventory_utils.update_item_supplier(
                link=link, payload=request.data,partial=(request.method == 'PATCH')
            )
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Item.DoesNotExist:
            return Response({'error': f"Item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating supplier link for item ID: {pk}", exc_info=True)
            return Response({'error': f"Error updating supplier link: {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['POST'], url_path='set-preferred-supplier', permission_classes=[IsAuthenticated])
    def set_preferred_supplier(self, request, pk):
        """Mark one item-supplier link as preferred (pass link_id in the body)"""
        try:
            item = self._get_company_item(pk)
            if item is None:
                return Response({'error': "Item not found or does not belong to your company."}, status=STATUS.HTTP_404_NOT_FOUND)

            link = self._get_company_link(item, request.data.get('link_id'))
            if link is None:
                return Response({'error': "Supplier link not found for this item."}, status=STATUS.HTTP_404_NOT_FOUND)

            is_set, message, data = self.inventory_utils.set_preferred_supplier(link)
            if is_set:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Item.DoesNotExist:
            return Response({'error': f"Item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error setting preferred supplier for item ID: {pk}", exc_info=True)
            return Response({'error': f"Error setting preferred supplier: {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('item', 'update')
    @action(detail=True, methods=['DELETE'], url_path='remove-supplier', permission_classes=[IsAuthenticated])
    def remove_supplier(self, request, pk):
        """Unlink a supplier from an item (pass link_id in the body or ?link_id=)"""
        try:
            item = self._get_company_item(pk)
            if item is None:
                return Response({'error': "Item not found or does not belong to your company."}, status=STATUS.HTTP_404_NOT_FOUND)

            link_id = request.data.get('link_id') or request.query_params.get('link_id')
            link = self._get_company_link(item, link_id)
            if link is None:
                return Response({'error': "Supplier link not found for this item."}, status=STATUS.HTTP_404_NOT_FOUND)

            is_removed, message = self.inventory_utils.remove_item_supplier(link)
            if is_removed:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Item.DoesNotExist:
            return Response({'error': f"Item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error removing supplier from item ID: {pk}", exc_info=True)
            return Response({'error': f"Error removing supplier: {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('item', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-item-history", permission_classes=[IsAuthenticated])
    def get_item_history(self, request, pk=None):
        try:
            subcategory = Item.objects.select_related(
                'company', 'sub_category', 'sub_category__category',
                'base_uom', 'purchase_uom', 'sale_uom'
            ).get(pk=pk)
            audit_history = get_object_audit_history(
                obj=subcategory,
                identifier_fields=build_identifier_fields(subcategory),
                label='Item',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except Item.DoesNotExist:
            return Response(
                {'error': f"Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @require_hrm_permission('item', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-item-model-history", permission_classes=[IsAuthenticated])
    def get_item_model_history(self, request):
        try:
            history = get_model_class_history(model_class=Item,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

