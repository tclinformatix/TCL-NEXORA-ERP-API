from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import AllocationUtils
from ..models import ResourceAssignment, ResourceConflict

import logging
logger = logging.getLogger(__name__)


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


class AssignmentViewSet(viewsets.ViewSet):
    FEATURE = 'resource-planning'

    @property
    def utils(self):
        return AllocationUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-assignments', permission_classes=[IsAuthenticated])
    def fetch_assignments(self, request):
        try:
            return Response(self.utils.fetch_assignments(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching assignments. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-assignment', permission_classes=[IsAuthenticated])
    def get_assignment(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching assignment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching assignment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-assignment', permission_classes=[IsAuthenticated])
    def create_assignment(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating assignment. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-assignment', permission_classes=[IsAuthenticated])
    def update_assignment(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating assignment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-assignment', permission_classes=[IsAuthenticated])
    def delete_assignment(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete assignment: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting assignment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting assignment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='confirm', permission_classes=[IsAuthenticated])
    def confirm(self, request, pk=None):
        try:
            return Response(self.utils.confirm(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error confirming assignment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error confirming assignment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='release', permission_classes=[IsAuthenticated])
    def release(self, request, pk=None):
        try:
            return Response(self.utils.release(pk), status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error releasing assignment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error releasing assignment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-assignment-history', permission_classes=[IsAuthenticated])
    def get_assignment_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ResourceAssignment.DoesNotExist:
            return Response({'error': f"Assignment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching assignment history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching assignment history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-assignment-model-history', permission_classes=[IsAuthenticated])
    def get_assignment_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ResourceAssignment,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching assignment model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class CapacityViewSet(viewsets.ViewSet):
    FEATURE = 'resource-planning'

    @property
    def utils(self):
        return AllocationUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utility information. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching utility information. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='capacity', permission_classes=[IsAuthenticated])
    def capacity(self, request):
        try:
            return Response(self.utils.capacity(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing capacity. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing capacity. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utilisation', permission_classes=[IsAuthenticated])
    def utilisation(self, request):
        try:
            return Response(self.utils.utilisation(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing utilisation. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing utilisation. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='heatmap', permission_classes=[IsAuthenticated])
    def heatmap(self, request):
        try:
            return Response(self.utils.heatmap(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing heatmap. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing heatmap. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='bench', permission_classes=[IsAuthenticated])
    def bench(self, request):
        try:
            return Response(self.utils.bench(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing bench. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing bench. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='conflicts', permission_classes=[IsAuthenticated])
    def conflicts(self, request):
        try:
            return Response(self.utils.fetch_conflicts(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching conflicts. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching conflicts. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'resolve-conflict')
    @action(detail=True, methods=['POST'], url_path='resolve-conflict', permission_classes=[IsAuthenticated])
    def resolve_conflict(self, request, pk=None):
        try:
            return Response(self.utils.resolve_conflict(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ResourceConflict.DoesNotExist:
            return Response({'error': f"Conflict not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error resolving conflict {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error resolving conflict. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
