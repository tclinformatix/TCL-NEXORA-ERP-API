from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError
from django.db.models import ProtectedError
import logging

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from ..utils.bin_location_utils import BinLocationUtils
from ..serializers import BinLocationDetailSerializer
from ..models import BinLocation
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class BinLocationViewSet(viewsets.ViewSet):

    @property
    def bin_location_utils(self):
        return BinLocationUtils(self.request)

    @require_hrm_permission('bin-location', 'view') 
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            data = self.bin_location_utils._bin_location_utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error("Error fetching bin location utility information", exc_info=True)
            return Response(
                {'error': f"Error fetching bin location utility information: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('bin-location', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-bin-locations', permission_classes=[IsAuthenticated])
    def fetch_bin_locations(self, request):
        try:
            data = self.bin_location_utils.get_bin_locations()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching bin locations", exc_info=True)
            return Response(
                {'error': f"Error fetching bin locations: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'create')
    @action(detail=False, methods=['POST'], url_path='create-bin-location', permission_classes=[IsAuthenticated])
    def create_bin_location(self, request):
        try:
            data = self.bin_location_utils.create_bin_location(request.data)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': f"Validation error: {flatten_error(e)}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error("Error creating bin location", exc_info=True)
            return Response(
                {'error': f"Error creating bin location: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update-bin-location', permission_classes=[IsAuthenticated])
    def update_bin_location(self, request, pk=None):
        try:
            bin_location = BinLocation.objects.select_related('warehouse').get(id=pk)
            is_updated, message, data = self.bin_location_utils.update_bin_location(
                bin_location=bin_location,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            if is_updated:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except BinLocation.DoesNotExist:
            return Response({'error': f"Bin location not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating bin location with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error updating bin location: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'view')
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_bin_location_detail(self, request, pk=None):
        try:
            bin_location = BinLocation.objects.select_related('warehouse').get(id=pk)
            serializer = BinLocationDetailSerializer(bin_location)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        except BinLocation.DoesNotExist:
            return Response({'error': f"Bin location not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching bin location detail with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching bin location detail: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-bin-location', permission_classes=[IsAuthenticated])
    def delete_bin_location(self, request, pk=None):
        try:
            bin_location = BinLocation.objects.get(id=pk)
            is_deleted, message = self.bin_location_utils.delete_bin_location(bin_location)
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except BinLocation.DoesNotExist:
            return Response({'error': f"Bin location not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete this bin location. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error deleting bin location with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error deleting bin location: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'protected')
    @action(detail=True, methods=['PATCH'], url_path='toggle-status', permission_classes=[IsAuthenticated])
    def toggle_status(self, request, pk=None):
        try:
            bin_location = BinLocation.objects.get(id=pk)
            is_toggled, message = self.bin_location_utils.toggle_bin_location_status(bin_location)
            if is_toggled:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except BinLocation.DoesNotExist:
            return Response({'error': f"Bin location not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error toggling bin location status with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error toggling bin location status: {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-bin-location-history', permission_classes=[IsAuthenticated])
    def get_bin_location_history(self, request, pk=None):
        try:
            bin_location = BinLocation.objects.select_related('warehouse').get(id=pk)
            audit_history = get_object_audit_history(
                obj=bin_location,
                identifier_fields=build_identifier_fields(bin_location),
                label='Bin Location',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except BinLocation.DoesNotExist:
            return Response({'error': f"Bin location not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching bin location history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching bin location history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching bin location history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bin-location', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-bin-location-model-history', permission_classes=[IsAuthenticated])
    def get_bin_location_model_history(self, request):
        try:
            history = get_model_class_history(model_class=BinLocation,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching bin location model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching bin location model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching bin location model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
