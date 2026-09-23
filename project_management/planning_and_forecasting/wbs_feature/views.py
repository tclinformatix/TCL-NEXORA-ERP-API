from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from .utils import WBSUtils
from ..models import ScheduleTask, TaskDependency, Milestone
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

import logging
logger = logging.getLogger(__name__)

FEATURE = 'planning-wbs'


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


class WBSTaskViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return WBSUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-tasks', permission_classes=[IsAuthenticated])
    def fetch_tasks(self, request):
        try:
            as_tree = str(request.query_params.get('tree', 'true')).lower() != 'false'
            return Response(self.utils.fetch_tasks(as_tree=as_tree), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching WBS tasks. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching tasks. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-task', permission_classes=[IsAuthenticated])
    def create_task(self, request):
        try:
            return Response(self.utils.create_task(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating task. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating task. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-task', permission_classes=[IsAuthenticated])
    def update_task(self, request, pk=None):
        try:
            return Response(self.utils.update_task(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ScheduleTask.DoesNotExist:
            return Response({'error': f"Task not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating task {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating task. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-task', permission_classes=[IsAuthenticated])
    def delete_task(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_task(pk)}, status=STATUS.HTTP_200_OK)
        except ScheduleTask.DoesNotExist:
            return Response({'error': f"Task not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting task {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting task. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'reorder')
    @action(detail=False, methods=['POST'], url_path='reorder', permission_classes=[IsAuthenticated])
    def reorder(self, request):
        try:
            return Response(self.utils.reorder_tasks(request.data), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error reordering tasks. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error reordering tasks. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='log-progress', permission_classes=[IsAuthenticated])
    def log_progress(self, request, pk=None):
        try:
            return Response(self.utils.log_progress(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScheduleTask.DoesNotExist:
            return Response({'error': f"Task not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error logging progress for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error logging progress. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-task-history', permission_classes=[IsAuthenticated])
    def get_task_history(self, request, pk=None):
        try:
            return Response(self.utils.get_task_history(pk), status=STATUS.HTTP_200_OK)
        except ScheduleTask.DoesNotExist:
            return Response({'error': f"Task not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching task history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching task history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-task-model-history', permission_classes=[IsAuthenticated])
    def get_task_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ScheduleTask,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching task model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class TaskDependencyViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return WBSUtils(self.request)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-dependency', permission_classes=[IsAuthenticated])
    def create_dependency(self, request):
        try:
            return Response(self.utils.create_dependency(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScheduleTask.DoesNotExist:
            return Response({'error': "Task not found."}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating dependency. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error creating dependency. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-dependency', permission_classes=[IsAuthenticated])
    def delete_dependency(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_dependency(pk)}, status=STATUS.HTTP_200_OK)
        except TaskDependency.DoesNotExist:
            return Response({'error': f"Dependency not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting dependency {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting dependency. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-task-dependency-history', permission_classes=[IsAuthenticated])
    def get_task_dependency_history(self, request, pk=None):
        try:
            task_dependency = TaskDependency.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=task_dependency,
                identifier_fields=build_identifier_fields(task_dependency),
                label='Task Dependency',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except TaskDependency.DoesNotExist:
            return Response({'error': f'Task dependency not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Task dependency history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-task-dependency-model-history', permission_classes=[IsAuthenticated])
    def get_task_dependency_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=TaskDependency,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Task dependency model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class MilestoneViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return WBSUtils(self.request)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-milestone', permission_classes=[IsAuthenticated])
    def create_milestone(self, request):
        try:
            return Response(self.utils.create_milestone(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating milestone. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error creating milestone. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-milestone', permission_classes=[IsAuthenticated])
    def update_milestone(self, request, pk=None):
        try:
            return Response(self.utils.update_milestone(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Milestone.DoesNotExist:
            return Response({'error': f"Milestone not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating milestone {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error updating milestone. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-milestone', permission_classes=[IsAuthenticated])
    def delete_milestone(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_milestone(pk)}, status=STATUS.HTTP_200_OK)
        except Milestone.DoesNotExist:
            return Response({'error': f"Milestone not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting milestone {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting milestone. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='sign-off', permission_classes=[IsAuthenticated])
    def sign_off(self, request, pk=None):
        try:
            return Response(self.utils.sign_off_milestone(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Milestone.DoesNotExist:
            return Response({'error': f"Milestone not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error signing off milestone {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error signing off milestone. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-milestone-history', permission_classes=[IsAuthenticated])
    def get_milestone_history(self, request, pk=None):
        try:
            milestone = Milestone.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=milestone,
                identifier_fields=build_identifier_fields(milestone),
                label='Milestone',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except Milestone.DoesNotExist:
            return Response({'error': f'Milestone not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Milestone history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-milestone-model-history', permission_classes=[IsAuthenticated])
    def get_milestone_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Milestone,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Milestone model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
