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

from .utils import ScopeUtils
from ..models import ScopeBaseline, Deliverable, ScopeItem, ScopeChangeRequest
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
import logging
logger = logging.getLogger(__name__)

FEATURE = 'planning-scope'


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


class ScopeBaselineViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return ScopeUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utility information. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching utility information. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-baselines', permission_classes=[IsAuthenticated])
    def fetch_baselines(self, request):
        try:
            return Response(self.utils.fetch_baselines(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching scope baselines. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching scope baselines. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-baseline', permission_classes=[IsAuthenticated])
    def get_baseline(self, request, pk=None):
        try:
            return Response(self.utils.get_baseline_detail(pk), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-baseline', permission_classes=[IsAuthenticated])
    def create_baseline(self, request):
        try:
            return Response(self.utils.create_baseline(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating scope baseline. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-baseline', permission_classes=[IsAuthenticated])
    def update_baseline(self, request, pk=None):
        try:
            return Response(self.utils.update_baseline(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-baseline', permission_classes=[IsAuthenticated])
    def delete_baseline(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_baseline(pk)}, status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete scope baseline: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            return Response(self.utils.submit_baseline(pk), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error submitting scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'freeze')
    @action(detail=True, methods=['POST'], url_path='freeze', permission_classes=[IsAuthenticated])
    def freeze(self, request, pk=None):
        try:
            return Response(self.utils.freeze_baseline(pk), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error freezing scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error freezing scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='set-current', permission_classes=[IsAuthenticated])
    def set_current(self, request, pk=None):
        try:
            return Response(self.utils.set_current(pk), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error setting current scope baseline {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error setting current scope baseline. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-baseline-history', permission_classes=[IsAuthenticated])
    def get_baseline_history(self, request, pk=None):
        try:
            return Response(self.utils.get_baseline_history(pk), status=STATUS.HTTP_200_OK)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': f"Scope baseline not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching scope baseline history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching scope baseline history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-baseline-model-history', permission_classes=[IsAuthenticated])
    def get_baseline_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ScopeBaseline,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching scope baseline model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class DeliverableViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return ScopeUtils(self.request)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-deliverable', permission_classes=[IsAuthenticated])
    def create_deliverable(self, request):
        try:
            return Response(self.utils.create_deliverable(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': "Scope baseline not found."}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating deliverable. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating deliverable. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-deliverable', permission_classes=[IsAuthenticated])
    def update_deliverable(self, request, pk=None):
        try:
            return Response(self.utils.update_deliverable(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Deliverable.DoesNotExist:
            return Response({'error': f"Deliverable not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating deliverable {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating deliverable. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-deliverable', permission_classes=[IsAuthenticated])
    def delete_deliverable(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_deliverable(pk)}, status=STATUS.HTTP_200_OK)
        except Deliverable.DoesNotExist:
            return Response({'error': f"Deliverable not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting deliverable {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting deliverable. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-deliverable-history', permission_classes=[IsAuthenticated])
    def get_deliverable_history(self, request, pk=None):
        try:
            deliverable = Deliverable.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=deliverable,
                identifier_fields=build_identifier_fields(deliverable),
                label='Deliverable',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except Deliverable.DoesNotExist:
            return Response({'error': f'Deliverable not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Deliverable history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-deliverable-model-history', permission_classes=[IsAuthenticated])
    def get_deliverable_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Deliverable,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Deliverable model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ScopeItemViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return ScopeUtils(self.request)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-scope-item', permission_classes=[IsAuthenticated])
    def create_scope_item(self, request):
        try:
            return Response(self.utils.create_scope_item(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': "Scope baseline not found."}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating scope item. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating scope item. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-scope-item', permission_classes=[IsAuthenticated])
    def update_scope_item(self, request, pk=None):
        try:
            return Response(self.utils.update_scope_item(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ScopeItem.DoesNotExist:
            return Response({'error': f"Scope item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating scope item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating scope item. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-scope-item', permission_classes=[IsAuthenticated])
    def delete_scope_item(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_scope_item(pk)}, status=STATUS.HTTP_200_OK)
        except ScopeItem.DoesNotExist:
            return Response({'error': f"Scope item not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting scope item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting scope item. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-scope-item-history', permission_classes=[IsAuthenticated])
    def get_scope_item_history(self, request, pk=None):
        try:
            scope_item = ScopeItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=scope_item,
                identifier_fields=build_identifier_fields(scope_item),
                label='Scope Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except ScopeItem.DoesNotExist:
            return Response({'error': f'Scope item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Scope item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-scope-item-model-history', permission_classes=[IsAuthenticated])
    def get_scope_item_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ScopeItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Scope item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ScopeChangeRequestViewSet(viewsets.ViewSet):
    @property
    def utils(self):
        return ScopeUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-change-requests', permission_classes=[IsAuthenticated])
    def fetch_change_requests(self, request):
        try:
            return Response(self.utils.fetch_change_requests(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching change requests. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching change requests. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-change-request', permission_classes=[IsAuthenticated])
    def get_change_request(self, request, pk=None):
        try:
            return Response(self.utils.get_cr_detail(pk), status=STATUS.HTTP_200_OK)
        except ScopeChangeRequest.DoesNotExist:
            return Response({'error': f"Change request not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching change request {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching change request. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-change-request', permission_classes=[IsAuthenticated])
    def create_change_request(self, request):
        try:
            return Response(self.utils.create_change_request(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScopeBaseline.DoesNotExist:
            return Response({'error': "Scope baseline not found."}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating change request. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating change request. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-change-request', permission_classes=[IsAuthenticated])
    def update_change_request(self, request, pk=None):
        try:
            return Response(self.utils.update_change_request(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ScopeChangeRequest.DoesNotExist:
            return Response({'error': f"Change request not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating change request {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating change request. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-line', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        try:
            return Response(self.utils.add_change_line(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except ScopeChangeRequest.DoesNotExist:
            return Response({'error': f"Change request not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding change line to {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error adding change line. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            return Response(self.utils.submit_change_request(pk), status=STATUS.HTTP_200_OK)
        except ScopeChangeRequest.DoesNotExist:
            return Response({'error': f"Change request not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting change request {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error submitting change request. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-change-request-history', permission_classes=[IsAuthenticated])
    def get_change_request_history(self, request, pk=None):
        try:
            return Response(self.utils.get_cr_history(pk), status=STATUS.HTTP_200_OK)
        except ScopeChangeRequest.DoesNotExist:
            return Response({'error': f"Change request not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching change request history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching change request history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-change-request-model-history', permission_classes=[IsAuthenticated])
    def get_change_request_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ScopeChangeRequest,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching CR model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
