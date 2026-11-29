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
from ..serializers import ItemSubCategoryDetailSerializer
from ...models import ItemSubCategory
from permission_manager.decorators import require_hrm_permission

import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e: ValidationError) -> str:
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
    
    @require_hrm_permission('item-sub-category', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils._item_sub_category_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching item sub-categories utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching item sub-categories utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-sub-category', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-subcategories', permission_classes=[IsAuthenticated])
    def fetch_subcategories(self, request):
        try:
            data = self.inventory_utils.get_subcategories()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching item sub-categories", exc_info=True)
            return Response(
                {'error': f"Error fetching item sub-categories: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-sub-category', 'view')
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

    @require_hrm_permission('item-sub-category', 'create')
    @action(detail=False, methods=['POST'], url_path='create-subcategory', permission_classes=[IsAuthenticated])
    def create_subcategory(self, request):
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

    @require_hrm_permission('item-sub-category', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update-subcategory', permission_classes=[IsAuthenticated])
    def update_subcategory(self, request, pk):
        try:
            subcategory = ItemSubCategory.objects.select_related('category', 'category__company').get(id=pk)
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

    @require_hrm_permission('item-sub-category', 'view')
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_subcategory_detail(self, request, pk=None):
        try:
            subcategory = ItemSubCategory.objects.select_related(
                'category', 'category__company'
            ).get(id=pk)
            serializer = ItemSubCategoryDetailSerializer(subcategory)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        except ItemSubCategory.DoesNotExist:
            return Response(
                {'error': f"Item sub-category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error fetching item sub-category detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching item sub-category detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('item-sub-category', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-subcategory', permission_classes=[IsAuthenticated])
    def delete_subcategory(self, request, pk):
        try:
            subcategory = ItemSubCategory.objects.get(id=pk)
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

    @require_hrm_permission('item-sub-category', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-item-subcategory-history", permission_classes=[IsAuthenticated])
    def get_item_subcategory_history(self, request, pk=None):
        try:
            subcategory = ItemSubCategory.objects.select_related(
                'category', 'category__company'
            ).get(id=pk)
            audit_history = get_object_audit_history(
                obj=subcategory,
                identifier_fields=build_identifier_fields(subcategory),
                label='Item Sub-Category',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except ItemSubCategory.DoesNotExist:
            return Response(
                {'error': f"Item sub-category not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item Sub-Category history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item Sub-Category history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item Sub-Category history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('item-sub-category', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-item-subcategory-model-history", permission_classes=[IsAuthenticated])
    def get_item_subcategory_model_history(self, request):
        try:
            history = get_model_class_history(model_class=ItemSubCategory,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Item Sub-Category model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Item Sub-Category model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Item Sub-Category model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
