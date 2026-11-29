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
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history
from ..models import WorkBreakdown
from .utils import WorkBreakdownUtils

logger = logging.getLogger(__name__)


def _flatten_validation_error(e):
    if hasattr(e, "message_dict") and e.message_dict:
        parts = [f"{field}: {'; '.join(str(m) for m in msgs)}" for field, msgs in e.message_dict.items()]
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class WorkBreakdownViewSet(viewsets.ViewSet):
    FEATURE_NAME = 'work-breakdown'

    @property
    def work_breakdown_utils(self):
        return WorkBreakdownUtils(self.request)
    
    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.work_breakdown_utils.utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching utility information of work breakdowns. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching utility information of work types. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-work-breakdowns', permission_classes=[IsAuthenticated])
    def fetch_work_breakdowns(self, request):
        try:
            data = self.work_breakdown_utils.fetch_work_breakdowns()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching work breakdowns. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching work breakdowns. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=False, methods=['GET'], url_path='get-work-breakdown-statistics', permission_classes=[IsAuthenticated])
    def get_work_breakdown_statistics(self, request):
        try:
            data = self.work_breakdown_utils.get_work_breakdown_statistics()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching work breakdown statistics. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching work breakdown statistics. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'view')
    @action(detail=True, methods=['GET'], url_path='get-work-breakdown', permission_classes=[IsAuthenticated])
    def get_work_breakdown_detail(self, request, pk=None):
        try:
            data = self.work_breakdown_utils.get_work_breakdown_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching work breakdown with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching work breakdown with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'create')
    @action(detail=False, methods=['POST'], url_path='create-work-breakdown', permission_classes=[IsAuthenticated])
    def create_work_breakdown(self, request):
        try:
            data = self.work_breakdown_utils.create_work_breakdown(request.data.copy())
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Error validating work breakdown create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while creating work breakdown. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating work breakdown. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-work-breakdown', permission_classes=[IsAuthenticated])
    def update_work_breakdown(self, request, pk=None):
        try:
            work_breakdown = WorkBreakdown.objects.select_related('work_type__company').get(id=pk)
            is_updated, message, data = self.work_breakdown_utils.update_work_breakdown(
                work_breakdown, request.data.copy()
            )
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except WorkBreakdown.DoesNotExist:
            return Response({'error': f"Work breakdown not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Error validating work breakdown update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating work breakdown with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating work breakdown. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-work-breakdown', permission_classes=[IsAuthenticated])
    def delete_work_breakdown(self, request, pk=None):
        try:
            work_breakdown = WorkBreakdown.objects.select_related('work_type__company').get(id=pk)
            is_deleted, message = self.work_breakdown_utils.delete_work_breakdown(work_breakdown)
            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except WorkBreakdown.DoesNotExist:
            return Response({'error': f"Work breakdown not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response(
                {'error': "Cannot delete work breakdown. It is referenced by other records."},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting work breakdown with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting work breakdown. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE_NAME, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-work-breakdown-history', permission_classes=[IsAuthenticated])
    def get_work_breakdown_history(self, request, pk=None):
        try:
            history = self.work_breakdown_utils.get_work_breakdown_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except WorkBreakdown.DoesNotExist:
            return Response({'error': f"Work Breakdown with ID {pk} does not exist."}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Work Breakdown history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Work Breakdown history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Work Breakdown history: {message}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE_NAME, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-work-breakdown-model-history', permission_classes=[IsAuthenticated])
    def get_work_breakdown_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=WorkBreakdown,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Work Breakdown model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Work Breakdown model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Work Breakdown model history: {message}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
