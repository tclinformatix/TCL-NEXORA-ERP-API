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
from ...models import Batch
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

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


class BatchViewSet(viewsets.ViewSet):
    """ViewSet for Batch master operations"""

    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @require_hrm_permission('batch', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils.get_batch_utils()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching batch utils", exc_info=True)
            return Response(
                {'error': f"Error fetching batch utils: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('batch', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_batches(self, request):
        """Fetch batches for the user's company (optional ?item_id=)"""
        try:
            data = self.inventory_utils.get_batches()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching batches", exc_info=True)
            return Response(
                {'error': f"Error fetching batches: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('batch', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_batch(self, request):
        """Create a new batch"""
        try:
            company = self.inventory_utils._get_company()
            data = request.data.copy()
            data['company'] = str(company.id)

            result = self.inventory_utils.create_batch(data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response({'error': f"Validation error: {msg}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error creating batch", exc_info=True)
            return Response(
                {'error': f"Error creating batch: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('batch', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_batch(self, request, pk):
        """Update a batch"""
        try:
            batch = Batch.objects.select_related('company').get(id=pk)
            company = self.inventory_utils._get_company()

            if batch.company != company:
                return Response(
                    {'error': "Batch not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

            is_updated, message, data = self.inventory_utils.update_batch(
                batch=batch,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )

            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except Batch.DoesNotExist:
            return Response({'error': f"Batch not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating batch with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating batch: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('batch', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_batch(self, request, pk):
        """Delete a batch"""
        try:
            batch = Batch.objects.get(id=pk)
            company = self.inventory_utils._get_company()

            if batch.company != company:
                return Response(
                    {'error': "Batch not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

            is_deleted, message = self.inventory_utils.delete_batch(batch)

            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except Batch.DoesNotExist:
            return Response({'error': f"Batch not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this batch. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting batch with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting batch: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('batch', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            batch = Batch.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=batch,
                identifier_fields=build_identifier_fields(batch),
                label='Batch',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except Batch.DoesNotExist:
            return Response({'error': f'Batch not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Batch history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('batch', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Batch,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Batch model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
