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
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

from .utils import (
    BudgetUtils, BudgetVersionUtils, BudgetLineUtils, BudgetCategoryUtils, BudgetCenterUtils,
    BudgetActualsUtils, CashflowUtils, RollingForecastUtils
)
from ..models import ProjectBudget, BudgetVersion, BudgetLine, BudgetCategory, CashflowBucket,CashflowPlan,RollingForecast

import logging
logger = logging.getLogger(__name__)

FEATURE = 'budget-planning'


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


class ProjectBudgetViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return BudgetUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-budgets', permission_classes=[IsAuthenticated])
    def fetch_budgets(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching budgets. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-budget-by-project', permission_classes=[IsAuthenticated])
    def fetch_budget_by_project(self, request):
        try:
            project_id = request.query_params.get('project_id')
            if not project_id:
                return Response({'error': "Project ID is required."}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(self.utils.get_budget_by_project(project_id), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching budget for project {project_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-budget', permission_classes=[IsAuthenticated])
    def get_budget(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except ProjectBudget.DoesNotExist:
            return Response({'error': f"Budget not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching budget {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching budget. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-budget', permission_classes=[IsAuthenticated])
    def create_budget(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating budget. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-budget', permission_classes=[IsAuthenticated])
    def update_budget(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ProjectBudget.DoesNotExist:
            return Response({'error': f"Budget not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating budget {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-budget', permission_classes=[IsAuthenticated])
    def delete_budget(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except ProjectBudget.DoesNotExist:
            return Response({'error': f"Budget not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete budget: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting budget {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting budget. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-budget-history', permission_classes=[IsAuthenticated])
    def get_budget_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ProjectBudget.DoesNotExist:
            return Response({'error': f"Budget not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching budget history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching budget history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-budget-model-history', permission_classes=[IsAuthenticated])
    def get_budget_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProjectBudget,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching budget model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class BudgetVersionViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return BudgetVersionUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-versions', permission_classes=[IsAuthenticated])
    def fetch_versions(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching versions. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-version', permission_classes=[IsAuthenticated])
    def get_version(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching version {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching version. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-version', permission_classes=[IsAuthenticated])
    def create_version(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating version. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-version', permission_classes=[IsAuthenticated])
    def update_version(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating version {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-version', permission_classes=[IsAuthenticated])
    def delete_version(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting version {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting version. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            return Response(self.utils.submit(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting version {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error submitting version. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'freeze')
    @action(detail=True, methods=['POST'], url_path='freeze', permission_classes=[IsAuthenticated])
    def freeze(self, request, pk=None):
        try:
            return Response(self.utils.freeze(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error freezing version {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error freezing version. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'revise')
    @action(detail=True, methods=['POST'], url_path='create-revision', permission_classes=[IsAuthenticated])
    def create_revision(self, request, pk=None):
        try:
            return Response(self.utils.create_revision(pk), status=STATUS.HTTP_201_CREATED)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating revision {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error creating revision. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='rollup', permission_classes=[IsAuthenticated])
    def rollup(self, request, pk=None):
        try:
            return Response(self.utils.rollup(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error computing rollup {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing rollup. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='allocations', permission_classes=[IsAuthenticated])
    def get_allocations(self, request, pk=None):
        try:
            return Response(self.utils.fetch_allocations(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching allocations {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching allocations. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='set-allocations', permission_classes=[IsAuthenticated])
    def set_allocations(self, request, pk=None):
        try:
            return Response(self.utils.set_allocations(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error setting allocations {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error setting allocations. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @property
    def actuals_utils(self):
        return BudgetActualsUtils(self.request)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='load-from-boq', permission_classes=[IsAuthenticated])
    def load_from_boq(self, request, pk=None):
        try:
            data = request.data.copy()
            data['version'] = pk
            return Response(self.actuals_utils.load_from_boq(data), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error loading from BOQ {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error loading from BOQ. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='load-resource-costs', permission_classes=[IsAuthenticated])
    def load_resource_costs(self, request, pk=None):
        try:
            data = request.data.copy()
            data['version'] = pk
            return Response(self.actuals_utils.load_resource_costs(data), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error loading resource costs {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error loading resource costs. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'sync-actuals')
    @action(detail=True, methods=['POST'], url_path='sync-actuals', permission_classes=[IsAuthenticated])
    def sync_actuals(self, request, pk=None):
        try:
            data = request.data.copy()
            data['version'] = pk
            return Response(self.actuals_utils.sync_actuals(data), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error syncing actuals {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error syncing actuals. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='variance', permission_classes=[IsAuthenticated])
    def variance(self, request, pk=None):
        try:
            return Response(self.actuals_utils.variance(pk), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching variance {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching variance. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-version-history', permission_classes=[IsAuthenticated])
    def get_version_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except BudgetVersion.DoesNotExist:
            return Response({'error': f"Version not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching version history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching version history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-version-model-history', permission_classes=[IsAuthenticated])
    def get_version_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=BudgetVersion,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching budget version model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        

class BudgetLineViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return BudgetLineUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request):
        try:
            version_id = request.query_params.get('version')
            if not version_id:
                return Response({'error': "version is required"}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(self.utils.fetch(version_id), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching lines. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-line', permission_classes=[IsAuthenticated])
    def get_line(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except BudgetLine.DoesNotExist:
            return Response({'error': f"Line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching line. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-line', permission_classes=[IsAuthenticated])
    def create_line(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating line. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-line', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except BudgetLine.DoesNotExist:
            return Response({'error': f"Line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-line', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except BudgetLine.DoesNotExist:
            return Response({'error': f"Line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting line {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting line. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=False, methods=['POST'], url_path='bulk-upsert', permission_classes=[IsAuthenticated])
    def bulk_upsert(self, request):
        try:
            return Response(self.utils.bulk_upsert(request.data.copy()), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error bulk-upserting lines. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='actual-links', permission_classes=[IsAuthenticated])
    def actual_links(self, request, pk=None):
        try:
            return Response(BudgetActualsUtils(request).fetch_actual_links(pk), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching actual links {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching actual links. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-budget-line-history', permission_classes=[IsAuthenticated])
    def get_budget_line_history(self, request, pk=None):
        try:
            budget_line = BudgetLine.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=budget_line,
                identifier_fields=build_identifier_fields(budget_line),
                label='Budget Line',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except BudgetLine.DoesNotExist:
            return Response({'error': f'Budget Line not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Budget Line history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-budget-line-model-history', permission_classes=[IsAuthenticated])
    def get_budget_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=BudgetLine,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Budget Line model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class BudgetCategoryViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return BudgetCategoryUtils(self.request)

    @property
    def center_utils(self):
        return BudgetCenterUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utility information. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-categories', permission_classes=[IsAuthenticated])
    def fetch_categories(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching categories. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-category', permission_classes=[IsAuthenticated])
    def create_category(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating category. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-category', permission_classes=[IsAuthenticated])
    def update_category(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except BudgetCategory.DoesNotExist:
            return Response({'error': f"Category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating category {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-category', permission_classes=[IsAuthenticated])
    def delete_category(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except BudgetCategory.DoesNotExist:
            return Response({'error': f"Category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete category: it is referenced by budget lines."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting category {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting category. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='seed-defaults', permission_classes=[IsAuthenticated])
    def seed_defaults(self, request):
        try:
            return Response(self.utils.seed_defaults(request.data.copy()), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error seeding categories. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='centers', permission_classes=[IsAuthenticated])
    def centers(self, request):
        try:
            return Response(self.center_utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching centers. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-budget-category-history', permission_classes=[IsAuthenticated])
    def get_budget_category_history(self, request, pk=None):
        try:
            budget_category = BudgetCategory.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=budget_category,
                identifier_fields=build_identifier_fields(budget_category),
                label='Budget Category',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except BudgetCategory.DoesNotExist:
            return Response({'error': f'Budget Category not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Budget Category history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-budget-category-model-history', permission_classes=[IsAuthenticated])
    def get_budget_category_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=BudgetCategory,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Budget Category model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class CashflowViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return CashflowUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching cashflow utilities. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-cashflow', permission_classes=[IsAuthenticated])
    def fetch_cashflow(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching cashflow. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=False, methods=['POST'], url_path='generate', permission_classes=[IsAuthenticated])
    def generate(self, request):
        try:
            return Response(self.utils.generate(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error generating cashflow. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cash-flow-plan-history', permission_classes=[IsAuthenticated])
    def get_cash_flow_plan_history(self, request, pk=None):
        try:
            cash_flow_plan = CashflowPlan.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=cash_flow_plan,
                identifier_fields=build_identifier_fields(cash_flow_plan),
                label='Cash Flow Plan',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except CashflowPlan.DoesNotExist:
            return Response({'error': f'Cash Flow Plan not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Cash Flow Plan history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cash-flow-plan-model-history', permission_classes=[IsAuthenticated])
    def get_cash_flow_plan_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=CashflowPlan,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Cash Flow Plan model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cash-flow-bucket-history', permission_classes=[IsAuthenticated])
    def get_cash_flow_bucket_history(self, request, pk=None):
        try:
            cash_flow_bucket = CashflowBucket.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=cash_flow_bucket,
                identifier_fields=build_identifier_fields(cash_flow_bucket),
                label='Cash Flow Bucket',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except CashflowBucket.DoesNotExist:
            return Response({'error': f'Cash Flow Bucket not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Cash Flow Bucket history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cash-flow-bucket-model-history', permission_classes=[IsAuthenticated])
    def get_cash_flow_bucket_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=CashflowBucket,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Cash Flow Bucket model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class RollingForecastViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RollingForecastUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-forecasts', permission_classes=[IsAuthenticated])
    def fetch_forecasts(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching forecasts. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-forecasts', permission_classes=[IsAuthenticated])
    def fetch_forecasts(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching forecasts. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'sync-actuals')
    @action(detail=False, methods=['POST'], url_path='recompute', permission_classes=[IsAuthenticated])
    def recompute(self, request):
        try:
            return Response(self.utils.recompute(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error recomputing forecast. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-rolling-forecast-history', permission_classes=[IsAuthenticated])
    def get_rolling_forecast_history(self, request, pk=None):
        try:
            rolling_forecast = RollingForecast.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=rolling_forecast,
                identifier_fields=build_identifier_fields(rolling_forecast),
                label='Rolling Forecast',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except RollingForecast.DoesNotExist:
            return Response({'error': f'Rolling Forecast not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Rolling Forecast history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-rolling-forecast-model-history', permission_classes=[IsAuthenticated])
    def get_rolling_forecast_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=RollingForecast,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Rolling Forecast model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
