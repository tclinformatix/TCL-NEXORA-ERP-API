from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from ..utils.inventory_utils import InventoryUtils
from ..serializers import UoMConversionListSerializer
from ...models import UoMConversion
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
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


class UoMConversionViewSet(viewsets.ViewSet):
    """ViewSet for UoM conversion operations"""

    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)

    @require_hrm_permission('uom-conversion', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils._uom_conversion_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching UoM conversion utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching UoM conversion utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('uom-conversion', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-conversions', permission_classes=[IsAuthenticated])
    def fetch_conversions(self, request):
        try:
            data = self.inventory_utils.get_uom_conversions()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching UoM conversions", exc_info=True)
            return Response(
                {'error': f"Error fetching UoM conversions: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'view')
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_conversion_detail(self, request, pk=None):
        try:
            conversion = UoMConversion.objects.select_related('company', 'from_uom', 'to_uom').get(id=pk)
            serializer = UoMConversionListSerializer(conversion)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        except UoMConversion.DoesNotExist:
            return Response(
                {'error': f"UoM conversion not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error fetching UoM conversion detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching UoM conversion detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'create')
    @action(detail=False, methods=['POST'], url_path='create-conversion', permission_classes=[IsAuthenticated])
    def create_conversion(self, request):
        try:
            result = self.inventory_utils.create_uom_conversion(request.data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response({'error': f"Validation error: {msg}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error creating UoM conversion", exc_info=True)
            return Response(
                {'error': f"Error creating UoM conversion: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-conversion', permission_classes=[IsAuthenticated])
    def update_conversion(self, request, pk):
        try:
            conversion = UoMConversion.objects.select_related('company').get(id=pk)
            is_updated, message, data = self.inventory_utils.update_uom_conversion(
                conversion=conversion,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except UoMConversion.DoesNotExist:
            return Response({'error': f"UoM conversion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating UoM conversion with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating UoM conversion: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-conversion', permission_classes=[IsAuthenticated])
    def delete_conversion(self, request, pk):
        try:
            conversion = UoMConversion.objects.select_related('company').get(id=pk)
            is_deleted, message = self.inventory_utils.delete_uom_conversion(conversion)
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except UoMConversion.DoesNotExist:
            return Response({'error': f"UoM conversion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this conversion. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting UoM conversion with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting UoM conversion: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-conversion-history', permission_classes=[IsAuthenticated])
    def get_conversion_history(self, request, pk=None):
        try:
            conversion = UoMConversion.objects.select_related('company', 'from_uom', 'to_uom').get(id=pk)
            audit_history = get_object_audit_history(
                obj=conversion,
                identifier_fields=build_identifier_fields(conversion),
                label='UoM Conversion',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except UoMConversion.DoesNotExist:
            return Response(
                {'error': f"UoM conversion not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching UoM conversion history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching UoM conversion history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching UoM conversion history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('uom-conversion', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-conversion-model-history', permission_classes=[IsAuthenticated])
    def get_conversion_model_history(self, request):
        try:
            history = get_model_class_history(model_class=UoMConversion,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching UoM conversion model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching UoM conversion model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching UoM conversion model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
