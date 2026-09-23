from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import ProjectScheduleUtils
from ..models import ProjectSchedule

import logging
logger = logging.getLogger(__name__)

FEATURE = 'planning-schedule'


def _vmsg(e):
    """
    Human-readable text for a validation error.

    Django's ValidationError carries `message_dict`/`messages`; DRF's carries
    `.detail` and neither of those, so this used to fall through to `str(e)` and
    put a raw repr in front of the user -- a create with a missing field showed
    "{'manager': [ErrorDetail(string='This field may not be null.', code='null')]}".
    `flatten_error` already understands both shapes.
    """
    return flatten_error(e)


class ProjectScheduleViewSet(viewsets.ViewSet):
    """ViewSet for the planning-baseline container (ProjectSchedule)."""

    @property
    def utils(self):
        return ProjectScheduleUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-schedules', permission_classes=[IsAuthenticated])
    def fetch_schedules(self, request):
        try:
            return Response(self.utils.fetch_project_schedules(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching schedules. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching schedules. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-schedule', permission_classes=[IsAuthenticated])
    def get_schedule(self, request, pk=None):
        try:
            return Response(self.utils.get_schedule_detail(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching schedule. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-schedule', permission_classes=[IsAuthenticated])
    def create_schedule(self, request):
        try:
            return Response(self.utils.create_schedule(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating schedule. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating schedule. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-schedule', permission_classes=[IsAuthenticated])
    def update_schedule(self, request, pk=None):
        try:
            return Response(self.utils.update_schedule(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating schedule. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-schedule', permission_classes=[IsAuthenticated])
    def delete_schedule(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_schedule(pk)}, status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete schedule: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting schedule. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'baseline')
    @action(detail=True, methods=['POST'], url_path='baseline', permission_classes=[IsAuthenticated])
    def baseline(self, request, pk=None):
        try:
            return Response(self.utils.baseline_schedule(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error baselining schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error baselining schedule. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'revise')
    @action(detail=True, methods=['POST'], url_path='create-revision', permission_classes=[IsAuthenticated])
    def create_revision(self, request, pk=None):
        try:
            return Response(self.utils.create_revision(pk), status=STATUS.HTTP_201_CREATED)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating schedule revision {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error creating schedule revision. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='instantiate-template', permission_classes=[IsAuthenticated])
    def instantiate_template(self, request, pk=None):
        try:
            return Response(self.utils.instantiate_template(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error instantiating template into {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error instantiating template. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='gantt', permission_classes=[IsAuthenticated])
    def gantt(self, request, pk=None):
        try:
            return Response(self.utils.get_gantt(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error building gantt for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error building gantt. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-variance', permission_classes=[IsAuthenticated])
    def get_variance(self, request, pk=None):
        try:
            persist = str(request.query_params.get('persist', 'false')).lower() == 'true'
            return Response(self.utils.get_variance(pk, persist=persist), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing variance for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing variance. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-schedule-history', permission_classes=[IsAuthenticated])
    def get_schedule_history(self, request, pk=None):
        try:
            return Response(self.utils.get_schedule_history(pk), status=STATUS.HTTP_200_OK)
        except ProjectSchedule.DoesNotExist:
            return Response({'error': f"Schedule not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching schedule history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching schedule history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-schedule-model-history', permission_classes=[IsAuthenticated])
    def get_schedule_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProjectSchedule,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching schedule model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
