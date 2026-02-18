from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission

from ..models import Supplier
from ..utils.supplier_utils import SupplierUtils

import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e):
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


class SupplierViewSet(viewsets.ViewSet):
    """ViewSet for Supplier CRUD operations"""

    @property
    def supplier_utils(self):
        return SupplierUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)

    @require_hrm_permission('supplier', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-suppliers', permission_classes=[IsAuthenticated])
    def fetch_suppliers(self, request):
        """Fetch all suppliers for the user's company with optional filters"""
        try:
            filters = {
                'supplier_name': request.query_params.get('supplier_name'),
                'country': request.query_params.get('country'),
                'is_foreign': request.query_params.get('is_foreign'),
                'search': request.query_params.get('search'),
            }
            filters = {k: v for k, v in filters.items() if v is not None}

            data = self.supplier_utils.fetch_suppliers(filters)
            return Response(data, status=STATUS.HTTP_200_OK)

        except Exception:
            logger.error("Unexpected error while fetching suppliers", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching suppliers"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('supplier', 'view')
    @action(detail=True, methods=['GET'], url_path='get-supplier', permission_classes=[IsAuthenticated])
    def get_supplier_detail(self, request, pk=None):
        """Get detailed information about a specific supplier"""
        try:
            data = self.supplier_utils.get_supplier_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching supplier with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching supplier with ID: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('supplier', 'create')
    @action(detail=False, methods=['POST'], url_path='create-supplier', permission_classes=[IsAuthenticated])
    def create_supplier(self, request):
        """Create a new supplier"""
        try:
            payload = request.data.copy()
            data = self.supplier_utils.create_supplier(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating supplier create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating supplier data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error("Unexpected error while creating supplier", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while creating supplier"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('supplier', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-supplier', permission_classes=[IsAuthenticated])
    def update_supplier(self, request, pk=None):
        """Update an existing supplier"""
        try:
            supplier = Supplier.objects.select_related('company', 'created_by').get(id=pk)
            payload = request.data.copy()

            is_updated, message, data = self.supplier_utils.update_supplier(supplier, payload)

            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except Supplier.DoesNotExist:
            return Response(
                {'error': f"Supplier not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating supplier update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error updating supplier with ID: {pk}", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while updating supplier"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('supplier', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-supplier', permission_classes=[IsAuthenticated])
    def delete_supplier(self, request, pk=None):
        """Delete a supplier"""
        try:
            supplier = Supplier.objects.get(id=pk)
            is_deleted, message = self.supplier_utils.delete_supplier(supplier)

            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except Supplier.DoesNotExist:
            return Response(
                {'error': f"Supplier not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete supplier. It has associated records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting supplier with ID: {pk}.\n{e}", exc_info=True)
            return Response(
                {'error': f"Error deleting supplier. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('supplier', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def get_supplier_dropdown(self, request):
        """Get suppliers for dropdown selection"""
        try:
            data = self.supplier_utils.get_supplier_dropdown()
            return Response(data, status=STATUS.HTTP_200_OK)

        except Exception:
            logger.error("Error fetching supplier dropdown", exc_info=True)
            return Response(
                {'error': "Error fetching supplier dropdown"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )