from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from ..utils.inventory_utils import InventoryUtils
from ...models import UoMConversion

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


class UoMConversionViewSet(viewsets.ViewSet):
    """ViewSet for UoM conversion operations"""

    @property
    def inventory_utils(self):
        return InventoryUtils(self.request)

    @action(detail=False, methods=['GET'], url_path='fetch-conversions', permission_classes=[IsAuthenticated])
    def fetch_conversions(self, request):
        """Fetch all UoM conversions for the user's company"""
        try:
            company = self.inventory_utils._get_company()
            data = self.inventory_utils.get_uom_conversions(company)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching UoM conversions", exc_info=True)
            return Response(
                {'error': f"Error fetching UoM conversions: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('inventory', 'create')
    @action(detail=False, methods=['POST'], url_path='create-conversion', permission_classes=[IsAuthenticated])
    def create_conversion(self, request):
        """Create a new UoM conversion"""
        try:
            company = self.inventory_utils._get_company()
            data = request.data.copy()
            data['company'] = str(company.id)

            result = self.inventory_utils.create_uom_conversion(data)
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

    @require_hrm_permission('inventory', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-conversion', permission_classes=[IsAuthenticated])
    def update_conversion(self, request, pk):
        """Update a UoM conversion"""
        try:
            conversion = UoMConversion.objects.select_related('company').get(id=pk)
            company = self.inventory_utils._get_company()

            if conversion.company != company:
                return Response(
                    {'error': "UoM conversion not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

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

    @require_hrm_permission('inventory', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-conversion', permission_classes=[IsAuthenticated])
    def delete_conversion(self, request, pk):
        """Delete a UoM conversion"""
        try:
            conversion = UoMConversion.objects.get(id=pk)
            company = self.inventory_utils._get_company()

            if conversion.company != company:
                return Response(
                    {'error': "UoM conversion not found or does not belong to your company."},
                    status=STATUS.HTTP_404_NOT_FOUND
                )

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
