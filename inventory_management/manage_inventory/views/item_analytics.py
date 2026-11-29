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


class ItemAnalyticsViewSet(viewsets.ViewSet):
    """ViewSet for Item operations"""
    
    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.inventory_utils.get_analytics_util()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching utils for item analytics", exc_info=True)
            return Response(
                {'error': f"Error fetching utils for item analytics: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='analytics/low-stock', permission_classes=[IsAuthenticated])
    def low_stock_items(self, request):
        """Get items with low stock levels"""
        try:
            data = self.inventory_utils.get_low_stock_items()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching low stock items", exc_info=True)
            return Response(
                {'error': f"Error fetching low stock items: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='analytics/reorder-suggestions', permission_classes=[IsAuthenticated])
    def reorder_suggestions(self, request):
        """Get low-stock items with a positive suggested order quantity"""
        try:
            data = self.inventory_utils.get_reorder_suggestions()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching reorder suggestions", exc_info=True)
            return Response(
                {'error': f"Error fetching reorder suggestions: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='analytics/category-summary', permission_classes=[IsAuthenticated])
    def category_summary(self, request):
        """Get summary statistics by category"""
        try:
            data = self.inventory_utils.get_category_summary()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching category summary", exc_info=True)
            return Response(
                {'error': f"Error fetching category summary: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item', 'view')
    @action(detail=False, methods=['GET'], url_path='analytics/item-type-distribution', permission_classes=[IsAuthenticated])
    def item_type_distribution(self, request):
        """Get distribution of items by type"""
        try:
            data = self.inventory_utils.get_item_type_distribution()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching item type distribution", exc_info=True)
            return Response(
                {'error': f"Error fetching item type distribution: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )