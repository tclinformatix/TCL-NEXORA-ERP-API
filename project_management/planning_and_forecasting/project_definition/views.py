from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from project_management.planning_and_forecasting.models.definition import ProjectStrategicAlignment
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import (
    PortfolioUtils, ProgramUtils, BusinessUnitUtils, ProjectCategoryUtils,
    StrategicGoalUtils, PlanningProfileUtils, PlanningTemplateUtils,
)
from ..models import (
    Portfolio, Program, BusinessUnit, ProjectCategory, StrategicGoal, ProjectPlanningProfile,
    PlanningTemplate,
)
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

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


# ===================== Portfolio =====================
class PortfolioViewSet(viewsets.ViewSet):
    FEATURE = 'planning-portfolio'

    @property
    def utils(self):
        return PortfolioUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching portfolios utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching portfolios utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-portfolios', permission_classes=[IsAuthenticated])
    def fetch_portfolios(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching portfolios. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching portfolios. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-portfolio', permission_classes=[IsAuthenticated])
    def get_portfolio(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Portfolio.DoesNotExist:
            return Response({'error': f"Portfolio not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching portfolio {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching portfolio. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-portfolio', permission_classes=[IsAuthenticated])
    def create_portfolio(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating portfolio. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating portfolio. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-portfolio', permission_classes=[IsAuthenticated])
    def update_portfolio(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Portfolio.DoesNotExist:
            return Response({'error': f"Portfolio not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating portfolio {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating portfolio. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-portfolio', permission_classes=[IsAuthenticated])
    def delete_portfolio(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Portfolio.DoesNotExist:
            return Response({'error': f"Portfolio not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete portfolio: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting portfolio {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting portfolio. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-health', permission_classes=[IsAuthenticated])
    def get_health(self, request, pk=None):
        try:
            return Response(self.utils.get_health(pk), status=STATUS.HTTP_200_OK)
        except Portfolio.DoesNotExist:
            return Response({'error': f"Portfolio not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error computing portfolio health {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error computing portfolio health. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-portfolio-history', permission_classes=[IsAuthenticated])
    def get_portfolio_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Portfolio.DoesNotExist:
            return Response({'error': f"Portfolio not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching portfolio history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching portfolio history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-portfolio-model-history', permission_classes=[IsAuthenticated])
    def get_portfolio_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Portfolio,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching portfolio model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Program =====================
class ProgramViewSet(viewsets.ViewSet):
    FEATURE = 'planning-program'

    @property
    def utils(self):
        return ProgramUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching programs utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching programs. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-programs', permission_classes=[IsAuthenticated])
    def fetch_programs(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching programs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching programs. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-program', permission_classes=[IsAuthenticated])
    def get_program(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching program {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching program. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-program', permission_classes=[IsAuthenticated])
    def create_program(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating program. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error creating program. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-program', permission_classes=[IsAuthenticated])
    def update_program(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating program {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error updating program. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-program', permission_classes=[IsAuthenticated])
    def delete_program(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete program: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting program {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting program. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='attach-project', permission_classes=[IsAuthenticated])
    def attach_project(self, request, pk=None):
        try:
            project_code = request.data.get('project_code') or request.data.get('project')
            if not project_code:
                return Response({'error': "project_code is required."}, status=STATUS.HTTP_400_BAD_REQUEST)
            data = self.utils.attach_project(pk, project_code, request.data.get('sort_order', 0))
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error attaching project to program {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error attaching project. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='detach-project', permission_classes=[IsAuthenticated])
    def detach_project(self, request, pk=None):
        try:
            project_code = request.data.get('project_code') or request.data.get('project')
            if not project_code:
                return Response({'error': "project_code is required."}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response({'message': self.utils.detach_project(pk, project_code)}, status=STATUS.HTTP_200_OK)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error detaching project from program {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error detaching project. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-program-history', permission_classes=[IsAuthenticated])
    def get_program_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Program.DoesNotExist:
            return Response({'error': f"Program not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching program history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching program history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-program-model-history', permission_classes=[IsAuthenticated])
    def get_program_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Program,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching program model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Generic reference-data ViewSet =====================
class _ReferenceDataViewSet(viewsets.ViewSet):
    FEATURE = 'planning-portfolio'
    utils_class = None
    model = None
    singular = 'record'

    @property
    def utils(self):
        return self.utils_class(self.request)

    def _list(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {self.singular} list. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _detail(self, request, pk):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.singular} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching {self.singular} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching {self.singular}. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _create(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating {self.singular}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _update(self, request, pk):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.singular} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating {self.singular} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _delete(self, request, pk):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.singular} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': f"Cannot delete {self.singular}: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting {self.singular} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting {self.singular}. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class BusinessUnitViewSet(_ReferenceDataViewSet):
    utils_class = BusinessUnitUtils
    model = BusinessUnit
    singular = 'Business unit'

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching business unit utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching business unit utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-business-units', permission_classes=[IsAuthenticated])
    def fetch_business_units(self, request):
        return self._list(request)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-business-unit', permission_classes=[IsAuthenticated])
    def get_business_unit(self, request, pk=None):
        return self._detail(request, pk)

    @require_hrm_permission('planning-portfolio', 'create')
    @action(detail=False, methods=['POST'], url_path='create-business-unit', permission_classes=[IsAuthenticated])
    def create_business_unit(self, request):
        return self._create(request)

    @require_hrm_permission('planning-portfolio', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-business-unit', permission_classes=[IsAuthenticated])
    def update_business_unit(self, request, pk=None):
        return self._update(request, pk)

    @require_hrm_permission('planning-portfolio', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-business-unit', permission_classes=[IsAuthenticated])
    def delete_business_unit(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-business-unit-history', permission_classes=[IsAuthenticated])
    def get_business_unit_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except BusinessUnit.DoesNotExist:
            return Response({'error': f"Business unit not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching business unit history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching business unit history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='get-business-unit-model-history', permission_classes=[IsAuthenticated])
    def get_business_unit_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=BusinessUnit,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching business unit model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ProjectCategoryViewSet(_ReferenceDataViewSet):
    utils_class = ProjectCategoryUtils
    model = ProjectCategory
    singular = 'Project category'

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching project category utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching project category utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-categories', permission_classes=[IsAuthenticated])
    def fetch_categories(self, request):
        return self._list(request)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-category', permission_classes=[IsAuthenticated])
    def get_category(self, request, pk=None):
        return self._detail(request, pk)

    @require_hrm_permission('planning-portfolio', 'create')
    @action(detail=False, methods=['POST'], url_path='create-category', permission_classes=[IsAuthenticated])
    def create_category(self, request):
        return self._create(request)

    @require_hrm_permission('planning-portfolio', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-category', permission_classes=[IsAuthenticated])
    def update_category(self, request, pk=None):
        return self._update(request, pk)

    @require_hrm_permission('planning-portfolio', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-category', permission_classes=[IsAuthenticated])
    def delete_category(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-category-history', permission_classes=[IsAuthenticated])
    def get_category_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ProjectCategory.DoesNotExist:
            return Response({'error': f"Project category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching project category history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching project category history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='get-category-model-history', permission_classes=[IsAuthenticated])
    def get_category_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProjectCategory,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching project category model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class StrategicGoalViewSet(_ReferenceDataViewSet):
    utils_class = StrategicGoalUtils
    model = StrategicGoal
    singular = 'Strategic goal'

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching strategic goals utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching strategic goals utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-strategic-goals', permission_classes=[IsAuthenticated])
    def fetch_strategic_goals(self, request):
        return self._list(request)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-strategic-goal', permission_classes=[IsAuthenticated])
    def get_strategic_goal(self, request, pk=None):
        return self._detail(request, pk)

    @require_hrm_permission('planning-portfolio', 'create')
    @action(detail=False, methods=['POST'], url_path='create-strategic-goal', permission_classes=[IsAuthenticated])
    def create_strategic_goal(self, request):
        return self._create(request)

    @require_hrm_permission('planning-portfolio', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-strategic-goal', permission_classes=[IsAuthenticated])
    def update_strategic_goal(self, request, pk=None):
        return self._update(request, pk)

    @require_hrm_permission('planning-portfolio', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-strategic-goal', permission_classes=[IsAuthenticated])
    def delete_strategic_goal(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=True, methods=['GET'], url_path='get-strategic-goal-history', permission_classes=[IsAuthenticated])
    def get_strategic_goal_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except StrategicGoal.DoesNotExist:
            return Response({'error': f"Strategic goal not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching strategic goal history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching strategic goal history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('planning-portfolio', 'view')
    @action(detail=False, methods=['GET'], url_path='get-strategic-goal-model-history', permission_classes=[IsAuthenticated])
    def get_strategic_goal_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=StrategicGoal,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching strategic goal model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Planning templates =====================
class PlanningTemplateViewSet(viewsets.ViewSet):
    FEATURE = 'planning-portfolio'

    @property
    def utils(self):
        return PlanningTemplateUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching template utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error fetching template utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-templates', permission_classes=[IsAuthenticated])
    def fetch_templates(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching templates. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-template', permission_classes=[IsAuthenticated])
    def get_template(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching template {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching template. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-template', permission_classes=[IsAuthenticated])
    def create_template(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating template. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-template', permission_classes=[IsAuthenticated])
    def update_template(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating template {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-template', permission_classes=[IsAuthenticated])
    def delete_template(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProtectedError:
            return Response({'error': "Cannot delete template: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting template {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting template. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-item', permission_classes=[IsAuthenticated])
    def add_item(self, request, pk=None):
        try:
            return Response(self.utils.add_item(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding template item to {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error adding template item. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path='delete-item/(?P<item_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk=None, item_id=None):
        try:
            return Response({'message': self.utils.delete_item(pk, item_id)}, status=STATUS.HTTP_200_OK)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting template item {item_id}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting template item. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-template-history', permission_classes=[IsAuthenticated])
    def get_template_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except PlanningTemplate.DoesNotExist:
            return Response({'error': f"Template not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching template history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching template history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-template-model-history', permission_classes=[IsAuthenticated])
    def get_template_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=PlanningTemplate,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching template model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Planning profile & alignment =====================
class PlanningProfileViewSet(viewsets.ViewSet):
    FEATURE = 'planning-schedule'

    @property
    def utils(self):
        return PlanningProfileUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except ProjectPlanningProfile.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching utils. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-projects', permission_classes=[IsAuthenticated])
    def get_projects(self, request):
        try:
            return Response(self.utils.get_projects(), status=STATUS.HTTP_200_OK)
        except ProjectPlanningProfile.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching projects. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching projects. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-planning-profile', permission_classes=[IsAuthenticated])
    def get_planning_profile(self, request, pk=None):
        try:
            return Response(self.utils.get_planning_profile(pk), status=STATUS.HTTP_200_OK)
        except ProjectPlanningProfile.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching planning profile {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching planning profile. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='set-planning-profile', permission_classes=[IsAuthenticated])
    def set_planning_profile(self, request, pk=None):
        try:
            return Response(self.utils.set_planning_profile(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error setting planning profile {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error setting planning profile. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-planning-history', permission_classes=[IsAuthenticated])
    def get_planning_history(self, request, pk=None):
        try:
            planning = ProjectPlanningProfile.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=planning,
                identifier_fields=build_identifier_fields(planning),
                label='Project Planning Profile',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProjectPlanningProfile.DoesNotExist:
            return Response({'error': f'Project Planning Profile not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Project Planning Profile history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-planning-model-history', permission_classes=[IsAuthenticated])
    def get_planning_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProjectPlanningProfile,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Project Planning Profile model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-aligned-goals', permission_classes=[IsAuthenticated])
    def get_aligned_goals(self, request, pk=None):
        try:
            return Response(self.utils.get_aligned_goals(pk), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching aligned goals for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching aligned goals. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='align-goal', permission_classes=[IsAuthenticated])
    def align_goal(self, request, pk=None):
        try:
            return Response(self.utils.align_goal(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error aligning goal for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error aligning goal. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='unalign-goal/(?P<goal_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def unalign_goal(self, request, pk=None, goal_id=None):
        try:
            return Response({'message': self.utils.unalign_goal(pk, goal_id)}, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error unaligning goal for {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error unaligning goal. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-goal-history', permission_classes=[IsAuthenticated])
    def get_goal_history(self, request, pk=None):
        try:
            goal = ProjectStrategicAlignment.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=goal,
                identifier_fields=build_identifier_fields(goal),
                label='Project Strategic Alignment',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProjectStrategicAlignment.DoesNotExist:
            return Response({'error': f'Project Strategic Alignment not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Project Strategic Alignment history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-goal-model-history', permission_classes=[IsAuthenticated])
    def get_goal_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProjectStrategicAlignment,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Project Strategic Alignment model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
