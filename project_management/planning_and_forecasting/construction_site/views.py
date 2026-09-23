"""Phase 11 · Site execution ViewSets (thin) — Work Measurement & physical EVM."""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import WorkMeasurementUtils
from ..models import WorkMeasurement

logger = logging.getLogger(__name__)

FEATURE = 'construction-site'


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


class WorkMeasurementViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return WorkMeasurementUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching measurements utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-measurements', permission_classes=[IsAuthenticated])
    def fetch_measurements(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching measurements. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-measurement', permission_classes=[IsAuthenticated])
    def get_measurement(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except WorkMeasurement.DoesNotExist:
            return Response({'error': f"Measurement not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching measurement {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-measurement', permission_classes=[IsAuthenticated])
    def create_measurement(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating measurement. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-measurement', permission_classes=[IsAuthenticated])
    def update_measurement(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except WorkMeasurement.DoesNotExist:
            return Response({'error': f"Measurement not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating measurement {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-measurement', permission_classes=[IsAuthenticated])
    def delete_measurement(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except WorkMeasurement.DoesNotExist:
            return Response({'error': f"Measurement not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting measurement {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'verify')
    @action(detail=True, methods=['POST'], url_path='verify-measurement', permission_classes=[IsAuthenticated])
    def verify_measurement(self, request, pk=None):
        try:
            return Response(self.utils.verify(pk), status=STATUS.HTTP_200_OK)
        except WorkMeasurement.DoesNotExist:
            return Response({'error': f"Measurement not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error verifying measurement {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='physical-progress', permission_classes=[IsAuthenticated])
    def physical_progress(self, request):
        try:
            project_code = request.query_params.get('project_code') or request.query_params.get('project')
            return Response(self.utils.physical_progress(project_code), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing physical progress. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-measurement-history', permission_classes=[IsAuthenticated])
    def get_measurement_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except WorkMeasurement.DoesNotExist:
            return Response({'error': f"Measurement not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching measurement history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-measurement-model-history', permission_classes=[IsAuthenticated])
    def get_measurement_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=WorkMeasurement, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching measurement model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
