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
from ...models import SerialNumber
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


class SerialNumberViewSet(viewsets.ViewSet):
    """ViewSet for Serial Number master operations"""

    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)
    
    @require_hrm_permission('serial', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.inventory_utils.get_serial_utils()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching serial number utils", exc_info=True)
            return Response(
                {'error': f"Error fetching serial number utils: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('serial', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_serials(self, request):
        """Fetch serial numbers for the user's company (optional ?item_id=, ?status=)"""
        try:
            data = self.inventory_utils.get_serial_numbers()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching serial numbers", exc_info=True)
            return Response(
                {'error': f"Error fetching serial numbers: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('serial', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_serial(self, request):
        """Create a new serial number"""
        try:
            company = self.inventory_utils._get_company()
            data = request.data.copy()
            data['company'] = str(company.id)

            result = self.inventory_utils.create_serial_number(data)
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response({'error': f"Validation error: {msg}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error creating serial number", exc_info=True)
            return Response(
                {'error': f"Error creating serial number: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('serial', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_serial(self, request, pk):
        """Update a serial number"""
        try:
            serial = SerialNumber.objects.select_related('company').get(id=pk)
            company = self.inventory_utils._get_company()

            if serial.company != company:
                return Response(
                    {'error': "Serial number not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

            is_updated, message, data = self.inventory_utils.update_serial_number(
                serial=serial,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )

            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except SerialNumber.DoesNotExist:
            return Response({'error': f"Serial number not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating serial number with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating serial number: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('serial', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_serial(self, request, pk):
        """Delete a serial number"""
        try:
            serial = SerialNumber.objects.get(id=pk)
            company = self.inventory_utils._get_company()

            if serial.company != company:
                return Response(
                    {'error': "Serial number not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

            is_deleted, message = self.inventory_utils.delete_serial_number(serial)

            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except SerialNumber.DoesNotExist:
            return Response({'error': f"Serial number not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this serial number. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting serial number with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting serial number: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('serial', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            batch = SerialNumber.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=batch,
                identifier_fields=build_identifier_fields(batch),
                label='Serial Number',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except SerialNumber.DoesNotExist:
            return Response({'error': f'Serial Number not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Serial Number history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('serial', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=SerialNumber,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Serial Number model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
