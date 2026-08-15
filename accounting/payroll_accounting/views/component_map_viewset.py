"""
Payroll component-account and location-cost-center mapping APIs.

Same conventions as ``payroll_config_viewset``: plain ViewSet, custom verb actions,
``@require_hrm_permission`` as the outer decorator, and the house error ladder.

Both viewsets share the `payroll-accounting` feature slug rather than declaring their own —
they are the same administrative surface as the config, and splitting them would mean an
admin could be granted the config but not the mappings that make it usable.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from audit.utils import (
    build_identifier_fields, get_model_class_history, get_object_audit_history,
)
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from accounting.payroll_accounting.models import (
    PayrollComponentAccountMap,
    PayrollEmployeeCostCenter,
    PayrollLocationCostCenterMap,
)
from accounting.payroll_accounting.utils.component_map_utils import (
    PayrollComponentAccountMapUtils,
    PayrollEmployeeCostCenterUtils,
    PayrollLocationCostCenterMapUtils,
)

logger = logging.getLogger(__name__)

FEATURE = 'payroll-accounting'


class _MapViewSetMixin:
    """Error ladder + not-found handling shared by both mapping viewsets."""

    model = None
    not_found_label = 'Mapping'

    def _error_response(self, e, context):
        message = flatten_error(e)
        if isinstance(e, self.model.DoesNotExist):
            return Response(
                {'error': f"{self.not_found_label} not found."},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        if isinstance(e, (DjangoValidationError, DRFValidationError)):
            logger.warning(f"Validation error in {context}: {message}")
            return Response(
                {'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST
            )
        if isinstance(e, IntegrityError):
            logger.error(f"Integrity error in {context}: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        if isinstance(e, DatabaseError):
            logger.error(f"Database error in {context}: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        logger.error(f"Unexpected error in {context}: {message}", exc_info=True)
        return Response(
            {'error': f"An unexpected error occurred. {message}"},
            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class PayrollComponentAccountMapViewSet(_MapViewSetMixin, viewsets.ViewSet):
    """Map HRM allowance / deduction / tax / bonus / overtime types to GL accounts."""

    model = PayrollComponentAccountMap
    not_found_label = 'Payroll component mapping'

    @property
    def map_utils(self):
        return PayrollComponentAccountMapUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-mappings', permission_classes=[IsAuthenticated])
    def fetch_mappings(self, request):
        """List mappings for a company. Pass ?company_id=<id>, optionally &component_kind=."""
        try:
            return Response(self.map_utils.list_maps(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'fetch payroll component mappings')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-mapping', permission_classes=[IsAuthenticated])
    def get_mapping(self, request, pk=None):
        try:
            return Response(self.map_utils.get_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'get payroll component mapping')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-mapping', permission_classes=[IsAuthenticated])
    def create_mapping(self, request):
        try:
            return Response(self.map_utils.create_map(), status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return self._error_response(e, 'create payroll component mapping')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='bulk-set-mappings', permission_classes=[IsAuthenticated])
    def bulk_set_mappings(self, request):
        """
        Create or update many mappings at once, so a whole allowance and deduction
        catalogue can be mapped in a single call. All-or-nothing.
        """
        try:
            return Response(self.map_utils.bulk_set_component_maps(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'bulk set payroll component mappings')

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT'], url_path='update-mapping', permission_classes=[IsAuthenticated])
    def update_mapping(self, request, pk=None):
        try:
            return Response(self.map_utils.update_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'update payroll component mapping')

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['POST'], url_path='deactivate-mapping', permission_classes=[IsAuthenticated])
    def deactivate_mapping(self, request, pk=None):
        """Soft delete — posted vouchers still reference the account this row chose."""
        try:
            return Response(self.map_utils.deactivate_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'deactivate payroll component mapping')

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-mapping-history', permission_classes=[IsAuthenticated])
    def get_mapping_history(self, request, pk=None):
        try:
            instance = PayrollComponentAccountMap.objects.select_related('company').get(pk=pk)
            return Response(
                get_object_audit_history(
                    obj=instance,
                    identifier_fields=build_identifier_fields(instance),
                    label='Payroll Component Account Map',
                ),
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            return self._error_response(e, 'fetch payroll component mapping history')

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-mapping-model-history', permission_classes=[IsAuthenticated])
    def get_mapping_model_history(self, request):
        try:
            return Response(
                get_model_class_history(model_class=PayrollComponentAccountMap, request=request),
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            return self._error_response(e, 'fetch payroll component mapping model history')


class PayrollEmployeeCostCenterViewSet(_MapViewSetMixin, viewsets.ViewSet):
    """
    Assign the cost center an individual employee's payroll is charged to.

    Backs the prompt shown when a payroll run is created: ``unassigned-employees`` lists who
    needs one, ``bulk-assign`` records the answers, and the assignments persist so the same
    employee is never asked about twice.
    """

    model = PayrollEmployeeCostCenter
    not_found_label = 'Payroll employee cost center assignment'

    @property
    def assignment_utils(self):
        return PayrollEmployeeCostCenterUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='unassigned-employees', permission_classes=[IsAuthenticated])
    def unassigned_employees(self, request):
        """
        Employees with no cost center, plus the cost centers available to assign, in one
        payload. This is what the payroll-run screen shows. Pass ?company_id=<id>.
        """
        try:
            return Response(
                self.assignment_utils.unassigned_employees(), status=STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._error_response(e, 'fetch employees needing a cost center')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-assignments', permission_classes=[IsAuthenticated])
    def fetch_assignments(self, request):
        """List existing assignments for a company. Pass ?company_id=<id>."""
        try:
            return Response(self.assignment_utils.list_maps(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'fetch employee cost center assignments')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='assign', permission_classes=[IsAuthenticated])
    def assign(self, request):
        """Assign a cost center to one employee."""
        try:
            return Response(self.assignment_utils.create_map(), status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return self._error_response(e, 'assign an employee cost center')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='bulk-assign', permission_classes=[IsAuthenticated])
    def bulk_assign(self, request):
        """
        Assign cost centers to many employees at once — the normal path from the payroll-run
        prompt, where several employees are flagged together. All-or-nothing.
        """
        try:
            return Response(self.assignment_utils.bulk_assign(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'bulk assign employee cost centers')

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT'], url_path='update-assignment', permission_classes=[IsAuthenticated])
    def update_assignment(self, request, pk=None):
        """Change where an employee's payroll is charged — after a transfer, for instance."""
        try:
            return Response(self.assignment_utils.update_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'update an employee cost center assignment')

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['POST'], url_path='deactivate-assignment', permission_classes=[IsAuthenticated])
    def deactivate_assignment(self, request, pk=None):
        """
        Drop the assignment and fall back to location-based resolution. The employee is
        flagged again if their location still resolves to nothing.
        """
        try:
            return Response(self.assignment_utils.deactivate_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'deactivate an employee cost center assignment')

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-assignment-history', permission_classes=[IsAuthenticated])
    def get_assignment_history(self, request, pk=None):
        try:
            instance = PayrollEmployeeCostCenter.objects.select_related('company').get(pk=pk)
            return Response(
                get_object_audit_history(
                    obj=instance,
                    identifier_fields=build_identifier_fields(instance),
                    label='Payroll Employee Cost Center',
                ),
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            return self._error_response(e, 'fetch employee cost center assignment history')


class PayrollLocationCostCenterMapViewSet(_MapViewSetMixin, viewsets.ViewSet):
    """Map HRM working locations to cost centers for payroll expense allocation."""

    model = PayrollLocationCostCenterMap
    not_found_label = 'Payroll location cost center mapping'

    @property
    def map_utils(self):
        return PayrollLocationCostCenterMapUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-mappings', permission_classes=[IsAuthenticated])
    def fetch_mappings(self, request):
        """List mappings for a company. Pass ?company_id=<id>."""
        try:
            return Response(self.map_utils.list_maps(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'fetch payroll location mappings')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='multi-cost-center-locations', permission_classes=[IsAuthenticated])
    def multi_cost_center_locations(self, request):
        """
        Advisory: locations with more than one active cost center and no mapping row, showing
        which one payroll currently charges and what the alternatives are. These post fine —
        map one only if a specific center is wanted. Pass ?company_id=<id>.
        """
        try:
            return Response(
                self.map_utils.multi_cost_center_locations(), status=STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._error_response(e, 'fetch multi cost center locations')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-mapping', permission_classes=[IsAuthenticated])
    def create_mapping(self, request):
        try:
            return Response(self.map_utils.create_map(), status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return self._error_response(e, 'create payroll location mapping')

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT'], url_path='update-mapping', permission_classes=[IsAuthenticated])
    def update_mapping(self, request, pk=None):
        try:
            return Response(self.map_utils.update_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'update payroll location mapping')

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['POST'], url_path='deactivate-mapping', permission_classes=[IsAuthenticated])
    def deactivate_mapping(self, request, pk=None):
        try:
            return Response(self.map_utils.deactivate_map(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'deactivate payroll location mapping')

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-mapping-history', permission_classes=[IsAuthenticated])
    def get_mapping_history(self, request, pk=None):
        try:
            instance = PayrollLocationCostCenterMap.objects.select_related('company').get(pk=pk)
            return Response(
                get_object_audit_history(
                    obj=instance,
                    identifier_fields=build_identifier_fields(instance),
                    label='Payroll Location Cost Center Map',
                ),
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            return self._error_response(e, 'fetch payroll location mapping history')
