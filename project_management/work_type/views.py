from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
import logging

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history
from ..models import WorkType
from .utils import WorkTypeUtils

logger = logging.getLogger(__name__)


def _flatten_validation_error(e):
    if hasattr(e, "message_dict") and e.message_dict:
        parts = [f"{field}: {'; '.join(str(m) for m in msgs)}" for field, msgs in e.message_dict.items()]
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class WorkTypeViewSet(viewsets.ViewSet):
    FEATURE_NAME = 'work-type'

    @property
    def work_type_utils(self):
        return WorkTypeUtils(self.request)
    
    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.work_type_utils.utility_informations()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching utility information of work types. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching utility information of work types. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-work-types', permission_classes=[IsAuthenticated])
    def fetch_work_types(self, request):
        try:
            data = self.work_type_utils.fetch_work_types()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching work types. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching work types. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='get-work-type-statistics', permission_classes=[IsAuthenticated])
    def get_work_type_statistics(self, request):
        try:
            data = self.work_type_utils.get_work_type_statistics()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching work type statistics. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching work type statistics. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=True, methods=['GET'], url_path='get-work-type', permission_classes=[IsAuthenticated])
    def get_work_type_detail(self, request, pk=None):
        try:
            data = self.work_type_utils.get_work_type_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching work type with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching work type with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'create')
    @action(detail=False, methods=['POST'], url_path='create-work-type', permission_classes=[IsAuthenticated])
    def create_work_type(self, request):
        try:
            data = self.work_type_utils.create_work_type(request.data.copy())
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Error validating work type create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while creating work type. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating work type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-work-type', permission_classes=[IsAuthenticated])
    def update_work_type(self, request, pk=None):
        try:
            work_type = WorkType.objects.get(id=pk)
            is_updated, message, data = self.work_type_utils.update_work_type(work_type, request.data.copy())
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except WorkType.DoesNotExist:
            return Response({'error': f"Work type not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Error validating work type update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating work type with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating work type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-work-type', permission_classes=[IsAuthenticated])
    def delete_work_type(self, request, pk=None):
        try:
            work_type = WorkType.objects.get(id=pk)
            is_deleted, message = self.work_type_utils.delete_work_type(work_type)
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except WorkType.DoesNotExist:
            return Response({'error': f"Work type not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete work type. It is being used by one or more work breakdowns."},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting work type with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting work type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-work-type-history', permission_classes=[IsAuthenticated])
    def get_work_type_history(self, request, pk=None):
        try:
            history = self.work_type_utils.get_work_type_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except WorkType.DoesNotExist:
            return Response({'error': f"Work Type with ID {pk} does not exist."}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Work Type history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Work Type history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Work Type history: {message}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE_NAME, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-work-type-model-history', permission_classes=[IsAuthenticated])
    def get_work_type_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=WorkType,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Work Type model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Work Type model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Work Type model history: {message}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
