"""Phase 11 · Subcontract package / work order / material-to-SC ViewSets (thin) — I1."""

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

from .subcontract_utils import (
    SubcontractPackageUtils, WorkOrderUtils, MaterialIssueToSubcontractorUtils,
)
from ..models import SubcontractPackage, SubcontractBOQLine, WorkOrder, MaterialIssueToSubcontractor

logger = logging.getLogger(__name__)

CONTRACT_FEATURE = 'construction-contract'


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


def _err(logger_msg, e):
    logger.error(f"{logger_msg} {flatten_error(e)}", exc_info=True)
    return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class SubcontractPackageViewSet(viewsets.ViewSet):
    FEATURE = CONTRACT_FEATURE

    @property
    def utils(self):
        return SubcontractPackageUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching packages.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-packages', permission_classes=[IsAuthenticated])
    def fetch_packages(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching packages.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-package', permission_classes=[IsAuthenticated])
    def get_package(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-package', permission_classes=[IsAuthenticated])
    def create_package(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error creating package.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-package', permission_classes=[IsAuthenticated])
    def update_package(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error updating package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-package', permission_classes=[IsAuthenticated])
    def delete_package(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error deleting package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request, pk=None):
        try:
            return Response(self.utils.fetch_lines(pk), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching lines for package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-line', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        try:
            return Response(self.utils.add_line(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error adding line to package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-line', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None):
        try:
            return Response(self.utils.update_line(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except SubcontractBOQLine.DoesNotExist:
            return Response({'error': f"Subcontract BOQ line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error updating line {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-line', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None):
        try:
            return Response(self.utils.delete_line(pk), status=STATUS.HTTP_200_OK)
        except SubcontractBOQLine.DoesNotExist:
            return Response({'error': f"Subcontract BOQ line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error deleting line {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            return Response(self.utils.get_line_history(pk), status=STATUS.HTTP_200_OK)
        except SubcontractBOQLine.DoesNotExist:
            return Response({'error': f"Subcontract BOQ line not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching line history {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=SubcontractBOQLine, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _err("Error fetching line model history.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='award-package', permission_classes=[IsAuthenticated])
    def award_package(self, request, pk=None):
        try:
            return Response(self.utils.award(pk), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error awarding package {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-package-history', permission_classes=[IsAuthenticated])
    def get_package_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except SubcontractPackage.DoesNotExist:
            return Response({'error': f"Package not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching package history {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-package-model-history', permission_classes=[IsAuthenticated])
    def get_package_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=SubcontractPackage, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _err("Error fetching package model history.", e)


class WorkOrderViewSet(viewsets.ViewSet):
    FEATURE = CONTRACT_FEATURE

    @property
    def utils(self):
        return WorkOrderUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching work orders utils.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-work-orders', permission_classes=[IsAuthenticated])
    def fetch_work_orders(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching work orders.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-work-order', permission_classes=[IsAuthenticated])
    def get_work_order(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except WorkOrder.DoesNotExist:
            return Response({'error': f"Work order not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching work order {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-work-order', permission_classes=[IsAuthenticated])
    def create_work_order(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error creating work order.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-work-order', permission_classes=[IsAuthenticated])
    def update_work_order(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except WorkOrder.DoesNotExist:
            return Response({'error': f"Work order not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error updating work order {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-work-order', permission_classes=[IsAuthenticated])
    def delete_work_order(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except WorkOrder.DoesNotExist:
            return Response({'error': f"Work order not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error deleting work order {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='issue-work-order', permission_classes=[IsAuthenticated])
    def issue_work_order(self, request, pk=None):
        try:
            return Response(self.utils.issue(pk), status=STATUS.HTTP_200_OK)
        except WorkOrder.DoesNotExist:
            return Response({'error': f"Work order not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error issuing work order {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-work-order-history', permission_classes=[IsAuthenticated])
    def get_work_order_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except WorkOrder.DoesNotExist:
            return Response({'error': f"Work order not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching work order history {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-work-order-model-history', permission_classes=[IsAuthenticated])
    def get_work_order_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=WorkOrder, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _err("Error fetching work order model history.", e)


class MaterialIssueToSubcontractorViewSet(viewsets.ViewSet):
    FEATURE = CONTRACT_FEATURE

    @property
    def utils(self):
        return MaterialIssueToSubcontractorUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching material-to-SC utils.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-records', permission_classes=[IsAuthenticated])
    def fetch_records(self, request):
        try:
            return Response(self.utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error fetching material-to-SC.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-record', permission_classes=[IsAuthenticated])
    def get_record(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except MaterialIssueToSubcontractor.DoesNotExist:
            return Response({'error': f"Record not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching material-to-SC {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-record', permission_classes=[IsAuthenticated])
    def create_record(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err("Error recording material-to-SC.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-record', permission_classes=[IsAuthenticated])
    def update_record(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except MaterialIssueToSubcontractor.DoesNotExist:
            return Response({'error': f"Record not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error updating material-to-SC {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-record', permission_classes=[IsAuthenticated])
    def delete_record(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except MaterialIssueToSubcontractor.DoesNotExist:
            return Response({'error': f"Record not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return _err(f"Error deleting material-to-SC {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-record-history', permission_classes=[IsAuthenticated])
    def get_record_history(self, request, pk=None):
        try:
            return Response(self.utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except MaterialIssueToSubcontractor.DoesNotExist:
            return Response({'error': f"Record not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return _err(f"Error fetching material-to-SC history {pk}.", e)

    @require_hrm_permission(CONTRACT_FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-record-model-history', permission_classes=[IsAuthenticated])
    def get_record_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=MaterialIssueToSubcontractor, search=request.query_params.get('search'),request=request),
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            return _err("Error fetching material-to-SC model history.", e)
