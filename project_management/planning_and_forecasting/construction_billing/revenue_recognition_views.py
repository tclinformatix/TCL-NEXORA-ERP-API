"""Phase 11 · POC Revenue Recognition ViewSet (thin) — F2."""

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

from .revenue_recognition_utils import RevenueRecognitionUtils
from ..models import RevenueRecognitionRun

logger = logging.getLogger(__name__)

FEATURE = 'construction-billing'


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


class RevenueRecognitionViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RevenueRecognitionUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching POC runs utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-runs', permission_classes=[IsAuthenticated])
    def fetch_runs(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching POC runs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-run', permission_classes=[IsAuthenticated])
    def get_run(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching POC run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['POST'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        try:
            return Response(self.utils.preview(request.data.copy()), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error previewing POC. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-run', permission_classes=[IsAuthenticated])
    def create_run(self, request):
        try:
            return Response(self.utils.run(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating POC run. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'edit')
    @action(detail=True, methods=['PATCH'], url_path='update-run', permission_classes=[IsAuthenticated])
    def update_run(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating POC run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-run', permission_classes=[IsAuthenticated])
    def delete_run(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting POC run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'post')
    @action(detail=True, methods=['POST'], url_path='post-run', permission_classes=[IsAuthenticated])
    def post_run(self, request, pk=None):
        try:
            return Response(self.utils.post(pk), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error posting POC run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'post')
    @action(detail=True, methods=['POST'], url_path='reverse-run', permission_classes=[IsAuthenticated])
    def reverse_run(self, request, pk=None):
        try:
            return Response(self.utils.reverse(pk), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error reversing POC run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-run-history', permission_classes=[IsAuthenticated])
    def get_run_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except RevenueRecognitionRun.DoesNotExist:
            return Response({'error': f"Run not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching POC run history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-run-model-history', permission_classes=[IsAuthenticated])
    def get_run_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=RevenueRecognitionRun, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching POC model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
