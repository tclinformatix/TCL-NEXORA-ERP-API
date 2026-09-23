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

from .utils import (
    RiskMatrixConfigUtils, RiskCategoryUtils, RiskUtils, RiskResponseUtils, RiskAnalyticsUtils,
    IssueUtils, AssumptionUtils, ConstraintUtils, PlanningDependencyUtils,
    RootCauseAnalysisUtils, LessonLearnedUtils,
)
from ..models import (
    RiskMatrixConfig, RiskCategory, Risk, RiskResponse,
    Issue, Assumption, Constraint, PlanningDependency, RootCauseAnalysis, LessonLearned,
)

import logging
logger = logging.getLogger(__name__)

FEATURE = 'risk-management'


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


class RiskMatrixConfigViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RiskMatrixConfigUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-configs', permission_classes=[IsAuthenticated])
    def fetch_configs(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching risk matrix configs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-config', permission_classes=[IsAuthenticated])
    def get_config(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except RiskMatrixConfig.DoesNotExist:
            return Response({'error': f"Config not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching config {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching config. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-config', permission_classes=[IsAuthenticated])
    def create_config(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating config. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-config', permission_classes=[IsAuthenticated])
    def update_config(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except RiskMatrixConfig.DoesNotExist:
            return Response({'error': f"Config not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating config {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-config', permission_classes=[IsAuthenticated])
    def delete_config(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except RiskMatrixConfig.DoesNotExist:
            return Response({'error': f"Config not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete config: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting config {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting config. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-config-history', permission_classes=[IsAuthenticated])
    def get_config_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except RiskMatrixConfig.DoesNotExist:
            return Response({'error': f"Config not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching config history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching config history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-config-model-history', permission_classes=[IsAuthenticated])
    def get_config_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=RiskMatrixConfig,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching config model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class RiskCategoryViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RiskCategoryUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-categories', permission_classes=[IsAuthenticated])
    def fetch_categories(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching risk categories. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-category', permission_classes=[IsAuthenticated])
    def get_category(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except RiskCategory.DoesNotExist:
            return Response({'error': f"Category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching category {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching category. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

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
        except RiskCategory.DoesNotExist:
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
        except RiskCategory.DoesNotExist:
            return Response({'error': f"Category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete category: it is referenced by risks."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting category {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting category. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-category-history', permission_classes=[IsAuthenticated])
    def get_category_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except RiskCategory.DoesNotExist:
            return Response({'error': f"Category not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching category history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching category history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-category-model-history', permission_classes=[IsAuthenticated])
    def get_category_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=RiskCategory,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching category model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class RiskViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RiskUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching risks. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-risks', permission_classes=[IsAuthenticated])
    def fetch_risks(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching risks. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-risk', permission_classes=[IsAuthenticated])
    def get_risk(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching risk. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-risk', permission_classes=[IsAuthenticated])
    def create_risk(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating risk. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-risk', permission_classes=[IsAuthenticated])
    def update_risk(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-risk', permission_classes=[IsAuthenticated])
    def delete_risk(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting risk. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='assess', permission_classes=[IsAuthenticated])
    def assess(self, request, pk=None):
        try:
            return Response(self.utils.assess(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error assessing risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error assessing risk. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='submit-acceptance', permission_classes=[IsAuthenticated])
    def submit_acceptance(self, request, pk=None):
        try:
            return Response(self.utils.submit_acceptance(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting acceptance {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error submitting acceptance. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'escalate')
    @action(detail=True, methods=['POST'], url_path='escalate', permission_classes=[IsAuthenticated])
    def escalate(self, request, pk=None):
        try:
            return Response(self.utils.escalate(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error escalating risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error escalating risk. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='escalations', permission_classes=[IsAuthenticated])
    def escalations(self, request, pk=None):
        try:
            return Response(self.utils.fetch_escalations(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching escalations {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching escalations. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='sync-schedule-impact', permission_classes=[IsAuthenticated])
    def sync_schedule_impact(self, request, pk=None):
        try:
            return Response(self.utils.sync_schedule_impact(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error syncing schedule impact {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error syncing schedule impact. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='close', permission_classes=[IsAuthenticated])
    def close(self, request, pk=None):
        try:
            return Response(self.utils.close(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error closing risk {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error closing risk. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-risk-history', permission_classes=[IsAuthenticated])
    def get_risk_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Risk.DoesNotExist:
            return Response({'error': f"Risk not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching risk history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching risk history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-risk-model-history', permission_classes=[IsAuthenticated])
    def get_risk_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Risk,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching risk model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class RiskResponseViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RiskResponseUtils(self.request)
    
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
    @action(detail=False, methods=['GET'], url_path='fetch-responses', permission_classes=[IsAuthenticated])
    def fetch_responses(self, request):
        try:
            risk_id = request.query_params.get('risk')
            if not risk_id:
                return Response({'error': "risk is required"}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(self.utils.fetch(risk_id), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching responses. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-response', permission_classes=[IsAuthenticated])
    def get_response(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except RiskResponse.DoesNotExist:
            return Response({'error': f"Response not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching response {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching response. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-response', permission_classes=[IsAuthenticated])
    def create_response(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating response. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-response', permission_classes=[IsAuthenticated])
    def update_response(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except RiskResponse.DoesNotExist:
            return Response({'error': f"Response not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating response {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-response', permission_classes=[IsAuthenticated])
    def delete_response(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except RiskResponse.DoesNotExist:
            return Response({'error': f"Response not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting response {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting response. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            return Response(self.utils.submit(pk), status=STATUS.HTTP_200_OK)
        except RiskResponse.DoesNotExist:
            return Response({'error': f"Response not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting response {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error submitting response. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-response-history', permission_classes=[IsAuthenticated])
    def get_response_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except RiskResponse.DoesNotExist:
            return Response({'error': f"Response not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching response history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching response history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-response-model-history', permission_classes=[IsAuthenticated])
    def get_response_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=RiskResponse,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching response model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class RiskAnalyticsViewSet(viewsets.ViewSet):
    """Read-only matrix / heatmap / exposure aggregations (slug `risk-management`)."""

    FEATURE = FEATURE

    @property
    def utils(self):
        return RiskAnalyticsUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='matrix', permission_classes=[IsAuthenticated])
    def matrix(self, request):
        try:
            return Response(self.utils.matrix(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building risk matrix. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='heatmap', permission_classes=[IsAuthenticated])
    def heatmap(self, request):
        try:
            return Response(self.utils.heatmap(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building risk heatmap. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='exposure', permission_classes=[IsAuthenticated])
    def exposure(self, request):
        try:
            return Response(self.utils.exposure(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building risk exposure. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class IssueViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return IssueUtils(self.request)
    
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
    @action(detail=False, methods=['GET'], url_path='fetch-issues', permission_classes=[IsAuthenticated])
    def fetch_issues(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching issues. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-issue', permission_classes=[IsAuthenticated])
    def get_issue(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Issue.DoesNotExist:
            return Response({'error': f"Issue not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching issue {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching issue. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-issue', permission_classes=[IsAuthenticated])
    def create_issue(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating issue. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-issue', permission_classes=[IsAuthenticated])
    def update_issue(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Issue.DoesNotExist:
            return Response({'error': f"Issue not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating issue {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-issue', permission_classes=[IsAuthenticated])
    def delete_issue(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Issue.DoesNotExist:
            return Response({'error': f"Issue not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting issue {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting issue. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-issue-history', permission_classes=[IsAuthenticated])
    def get_issue_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Issue.DoesNotExist:
            return Response({'error': f"Issue not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching issue history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching issue history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-issue-model-history', permission_classes=[IsAuthenticated])
    def get_issue_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Issue,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching issue model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class _ScopedLogViewSet(viewsets.ViewSet):
    """Generic CRUD viewset for the scope-linked governance logs (assumptions/constraints/dependencies)."""

    FEATURE = FEATURE
    utils_class = None
    model = None
    noun = "record"

    @property
    def utils(self):
        return self.utils_class(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {self.noun} utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-items', permission_classes=[IsAuthenticated])
    def fetch_items(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {self.noun}s. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-item', permission_classes=[IsAuthenticated])
    def get_item(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.noun} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching {self.noun} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching {self.noun}. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-item', permission_classes=[IsAuthenticated])
    def create_item(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating {self.noun}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-item', permission_classes=[IsAuthenticated])
    def update_item(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.noun} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating {self.noun} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-item', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.noun} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting {self.noun} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting {self.noun}. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-item-history', permission_classes=[IsAuthenticated])
    def get_item_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except self.model.DoesNotExist:
            return Response({'error': f"{self.noun} not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching {self.noun} history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-item-model-history', permission_classes=[IsAuthenticated])
    def get_item_model_history(self, request):
        try:
            return Response(get_model_class_history(self.model,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching {self.noun} model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class AssumptionViewSet(_ScopedLogViewSet):
    utils_class = AssumptionUtils
    model = Assumption
    noun = "Assumption"


class ConstraintViewSet(_ScopedLogViewSet):
    utils_class = ConstraintUtils
    model = Constraint
    noun = "Constraint"


class PlanningDependencyViewSet(_ScopedLogViewSet):
    utils_class = PlanningDependencyUtils
    model = PlanningDependency
    noun = "Dependency"


class RootCauseAnalysisViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return RootCauseAnalysisUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-rca', permission_classes=[IsAuthenticated])
    def fetch_rca(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching RCA. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-rca', permission_classes=[IsAuthenticated])
    def create_rca(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating RCA. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-rca', permission_classes=[IsAuthenticated])
    def update_rca(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except RootCauseAnalysis.DoesNotExist:
            return Response({'error': f"RCA not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating RCA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-rca', permission_classes=[IsAuthenticated])
    def delete_rca(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except RootCauseAnalysis.DoesNotExist:
            return Response({'error': f"RCA not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting RCA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting RCA. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class LessonLearnedViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return LessonLearnedUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching lessons utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-lessons', permission_classes=[IsAuthenticated])
    def fetch_lessons(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching lessons. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='search', permission_classes=[IsAuthenticated])
    def search(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error searching lessons. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-lesson', permission_classes=[IsAuthenticated])
    def get_lesson(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except LessonLearned.DoesNotExist:
            return Response({'error': f"Lesson not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching lesson {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching lesson. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-lesson', permission_classes=[IsAuthenticated])
    def create_lesson(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating lesson. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-lesson', permission_classes=[IsAuthenticated])
    def update_lesson(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except LessonLearned.DoesNotExist:
            return Response({'error': f"Lesson not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating lesson {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-lesson', permission_classes=[IsAuthenticated])
    def delete_lesson(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except LessonLearned.DoesNotExist:
            return Response({'error': f"Lesson not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting lesson {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting lesson. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-lesson-history', permission_classes=[IsAuthenticated])
    def get_lesson_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except LessonLearned.DoesNotExist:
            return Response({'error': f"Lesson not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching lesson history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching lesson history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-lesson-model-history', permission_classes=[IsAuthenticated])
    def get_lesson_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=LessonLearned,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching lesson model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
