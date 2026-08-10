from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from ..models import VendorType
from ..utils.vendor_type_utils import VendorTypeUtils

import logging

logger = logging.getLogger(__name__)


def _flatten(e):
    if hasattr(e, "message_dict") and e.message_dict:
        return " | ".join(f"{f}: {'; '.join(str(m) for m in msgs)}" for f, msgs in e.message_dict.items())
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class VendorTypeViewSet(viewsets.ViewSet):
    """Configure vendor types and their dynamic attribute schema."""

    @property
    def type_utils(self):
        return VendorTypeUtils(self.request)

    @require_hrm_permission('vendor-types', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-types', permission_classes=[IsAuthenticated])
    def fetch_types(self, request):
        try:
            filters = {
                'is_active': request.query_params.get('is_active'),
                'search': request.query_params.get('search'),
            }
            filters = {k: v for k, v in filters.items() if v is not None}
            return Response(self.type_utils.fetch_types(filters), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching vendor types", exc_info=True)
            return Response({'error': "Error fetching vendor types"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def dropdown(self, request):
        try:
            return Response(self.type_utils.get_type_dropdown(), status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Error fetching vendor type dropdown", exc_info=True)
            return Response({'error': "Error fetching vendor type dropdown"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'view')
    @action(detail=True, methods=['GET'], url_path='get-type', permission_classes=[IsAuthenticated])
    def get_type(self, request, pk=None):
        try:
            return Response(self.type_utils.get_type_detail(pk), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching vendor type {pk}", exc_info=True)
            return Response({'error': "Error fetching vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'create')
    @action(detail=False, methods=['POST'], url_path='create-type', permission_classes=[IsAuthenticated])
    def create_type(self, request):
        try:
            return Response(self.type_utils.create_type(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Error creating vendor type", exc_info=True)
            return Response({'error': "Error creating vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-type', permission_classes=[IsAuthenticated])
    def update_type(self, request, pk=None):
        try:
            return Response(self.type_utils.update_type(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error updating vendor type {pk}", exc_info=True)
            return Response({'error': "Error updating vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-type', permission_classes=[IsAuthenticated])
    def delete_type(self, request, pk=None):
        try:
            _, message = self.type_utils.delete_type(pk)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete a vendor type in use. Deactivate it instead."},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error deleting vendor type {pk}", exc_info=True)
            return Response({'error': "Error deleting vendor type"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ---------------------------------------------------------------- attributes

    @require_hrm_permission('vendor-types', 'update')
    @action(detail=True, methods=['POST'], url_path='upsert-attribute', permission_classes=[IsAuthenticated])
    def upsert_attribute(self, request, pk=None):
        try:
            payload = request.data.copy()
            attribute_id = payload.pop('attribute_id', None)
            if isinstance(attribute_id, list):
                attribute_id = attribute_id[0] if attribute_id else None
            data = self.type_utils.upsert_attribute(pk, payload, attribute_id=attribute_id)
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error upserting attribute for vendor type {pk}", exc_info=True)
            return Response({'error': "Error saving attribute"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'update')
    @action(detail=True, methods=['POST'], url_path='delete-attribute', permission_classes=[IsAuthenticated])
    def delete_attribute(self, request, pk=None):
        try:
            attribute_id = request.data.get('attribute_id')
            _, message = self.type_utils.delete_attribute(pk, attribute_id)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error(f"Error deleting attribute for vendor type {pk}", exc_info=True)
            return Response({'error': "Error deleting attribute"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # -------------------------------------------------------------- audit logs

    @require_hrm_permission('vendor-types', 'view')
    @action(detail=True, methods=['GET'], url_path='get-vendor-type-history', permission_classes=[IsAuthenticated])
    def get_vendor_type_history(self, request, pk=None):
        try:
            vendor_type = VendorType.objects.select_related('company').get(id=pk)
            history = get_object_audit_history(
                obj=vendor_type, identifier_fields=build_identifier_fields(vendor_type), label='Vendor Type',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except VendorType.DoesNotExist:
            return Response({'error': f"Vendor type not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching vendor type history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-types', 'view')
    @action(detail=False, methods=['GET'], url_path='get-vendor-type-model-history', permission_classes=[IsAuthenticated])
    def get_vendor_type_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=VendorType,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching vendor type model history: {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
