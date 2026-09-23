"""Phase 11 · Site execution ViewSets (thin) — J1 + J2. Slug `construction-site`."""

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

from .site_exec_utils import (
    MaterialReconciliationUtils, EquipmentLogUtils, DailyProgressReportUtils, ProductivityNormUtils,
)
from ..models import MaterialReconciliation, EquipmentLog, DailyProgressReport, DPRLine, ProductivityNorm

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


def _500(msg, e):
    logger.error(f"{msg} {flatten_error(e)}", exc_info=True)
    return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class MaterialReconciliationViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return MaterialReconciliationUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching reconciliations utils.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_recs(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching reconciliations.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_rec(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except MaterialReconciliation.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching reconciliation.", e)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_rec(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error creating reconciliation.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_rec(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except MaterialReconciliation.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error updating reconciliation.", e)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_rec(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except MaterialReconciliation.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error deleting reconciliation.", e)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_rec_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except MaterialReconciliation.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching reconciliation history.", e)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_rec_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=MaterialReconciliation, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _500("Error fetching reconciliation model history.", e)


class EquipmentLogViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return EquipmentLogUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching equipment logs utils.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_logs(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching equipment logs.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_log(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except EquipmentLog.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching equipment log.", e)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_log(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error creating equipment log.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_log(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except EquipmentLog.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error updating equipment log.", e)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_log(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except EquipmentLog.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error deleting equipment log.", e)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_log_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except EquipmentLog.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching equipment log history.", e)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_log_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=EquipmentLog, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _500("Error fetching equipment log model history.", e)


class DailyProgressReportViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return DailyProgressReportUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching DPRs utils.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_dprs(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching DPRs.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_dpr(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching DPR.", e)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_dpr(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error creating DPR.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_dpr(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error updating DPR.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-lines', permission_classes=[IsAuthenticated])
    def get_lines(self, request, pk=None):
        try:
            return Response(self.utils.fetch_lines(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching DPR lines.", e)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-line', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        try:
            return Response(self.utils.add_line(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error adding DPR line.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-line', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None):
        try:
            return Response(self.utils.update_line(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except DPRLine.DoesNotExist:
            return Response({'error': f"DPR line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error updating DPR line.", e)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-line', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None):
        try:
            return Response(self.utils.delete_line(pk), status=STATUS.HTTP_200_OK)
        except DPRLine.DoesNotExist:
            return Response({'error': f"DPR line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error deleting DPR line.", e)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            return Response(self.utils.get_line_history(pk), status=STATUS.HTTP_200_OK)
        except DPRLine.DoesNotExist:
            return Response({'error': f"DPR line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching DPR line history.", e)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=DPRLine, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _500("Error fetching DPR line model history.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit_dpr(self, request, pk=None):
        try:
            return Response(self.utils.submit(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error submitting DPR.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve_dpr(self, request, pk=None):
        try:
            return Response(self.utils.approve(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error approving DPR.", e)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_dpr(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error deleting DPR.", e)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_dpr_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except DailyProgressReport.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching DPR history.", e)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_dpr_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=DailyProgressReport, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _500("Error fetching DPR model history.", e)


class ProductivityNormViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return ProductivityNormUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching productivity norms utils.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_norms(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error fetching productivity norms.", e)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='details', permission_classes=[IsAuthenticated])
    def get_norm(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except ProductivityNorm.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching productivity norm.", e)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_norm(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error creating productivity norm.", e)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_norm(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ProductivityNorm.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _500("Error updating productivity norm.", e)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_norm(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except ProductivityNorm.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error deleting productivity norm.", e)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_norm_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except ProductivityNorm.DoesNotExist:
            return Response({'error': f"Not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _500("Error fetching productivity norm history.", e)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_norm_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProductivityNorm, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _500("Error fetching productivity norm model history.", e)
