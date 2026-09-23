"""Phase 11 · Variation Order ViewSet (thin) — H1."""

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

from .vo_utils import VariationOrderUtils
from ..models import VariationOrder, VariationOrderLine

logger = logging.getLogger(__name__)

FEATURE = 'construction-vo'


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


class VariationOrderViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return VariationOrderUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching VOs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-vos', permission_classes=[IsAuthenticated])
    def fetch_vos(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching VOs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-vo', permission_classes=[IsAuthenticated])
    def get_vo(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching VO {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-vo', permission_classes=[IsAuthenticated])
    def create_vo(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating VO. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-vo', permission_classes=[IsAuthenticated])
    def update_vo(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating VO {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-vo', permission_classes=[IsAuthenticated])
    def delete_vo(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting VO {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request, pk=None):
        try:
            return Response(self.utils.fetch_lines(pk), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching VO lines {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-line', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        try:
            return Response(self.utils.add_line(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding VO line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-line', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None):
        try:
            return Response(self.utils.update_line(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except VariationOrderLine.DoesNotExist:
            return Response({'error': f"VO line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating VO line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-line', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None):
        try:
            return Response(self.utils.delete_line(pk), status=STATUS.HTTP_200_OK)
        except VariationOrderLine.DoesNotExist:
            return Response({'error': f"VO line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting VO line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            return Response(self.utils.get_line_history(pk), status=STATUS.HTTP_200_OK)
        except VariationOrderLine.DoesNotExist:
            return Response({'error': f"VO line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching VO line history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=VariationOrderLine, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching VO line model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit-vo', permission_classes=[IsAuthenticated])
    def submit_vo(self, request, pk=None):
        try:
            return Response(self.utils.submit(pk), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting VO {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-vo-history', permission_classes=[IsAuthenticated])
    def get_vo_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except VariationOrder.DoesNotExist:
            return Response({'error': f"VO not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching VO history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-vo-model-history', permission_classes=[IsAuthenticated])
    def get_vo_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=VariationOrder, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching VO model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
