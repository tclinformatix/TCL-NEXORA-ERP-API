"""
Phase 7 · Part 1 — Quality Planning thin ViewSets.

Each action parses the request, delegates to a ``*Utils`` method, and translates
exceptions to HTTP (mirrors ``risk_feature/views.py``). Feature slug
``quality-planning``.
"""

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
    QualityStandardUtils, QualityPlanUtils, AcceptanceCriterionUtils, DefectUtils,
    InspectionPlanUtils, TestPlanUtils, InspectionUtils, ChecklistUtils,
    NCRUtils, CAPAUtils, AuditFindingUtils, QualityKPIUtils,
)
from ..models import (
    QualityStandard, QualityPlan, AcceptanceCriterion, Defect,
    InspectionPlan, InspectionItem, TestPlan, TestCase, Inspection,
    Checklist, ChecklistItem, ChecklistRun,
    NonConformanceReport, CorrectivePreventiveAction, AuditFinding, QualityKPISnapshot,
)

import logging
logger = logging.getLogger(__name__)

FEATURE = 'quality-planning'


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


class QualityStandardViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return QualityStandardUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-standards', permission_classes=[IsAuthenticated])
    def fetch_standards(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching quality standards. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-standard', permission_classes=[IsAuthenticated])
    def get_standard(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except QualityStandard.DoesNotExist:
            return Response({'error': f"Standard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching standard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching standard. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-standard', permission_classes=[IsAuthenticated])
    def create_standard(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating standard. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-standard', permission_classes=[IsAuthenticated])
    def update_standard(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except QualityStandard.DoesNotExist:
            return Response({'error': f"Standard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating standard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-standard', permission_classes=[IsAuthenticated])
    def delete_standard(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except QualityStandard.DoesNotExist:
            return Response({'error': f"Standard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete standard: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting standard {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting standard. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-standard-history', permission_classes=[IsAuthenticated])
    def get_standard_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except QualityStandard.DoesNotExist:
            return Response({'error': f"Standard not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching standard history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching standard history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-standard-model-history', permission_classes=[IsAuthenticated])
    def get_standard_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=QualityStandard,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching standard model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class QualityPlanViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return QualityPlanUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-plans', permission_classes=[IsAuthenticated])
    def fetch_plans(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching quality plans. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-plan', permission_classes=[IsAuthenticated])
    def get_plan(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except QualityPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-plan', permission_classes=[IsAuthenticated])
    def create_plan(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating plan. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-plan', permission_classes=[IsAuthenticated])
    def update_plan(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except QualityPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-plan', permission_classes=[IsAuthenticated])
    def delete_plan(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except QualityPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete plan: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-plan-history', permission_classes=[IsAuthenticated])
    def get_plan_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except QualityPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching plan history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching plan history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-plan-model-history', permission_classes=[IsAuthenticated])
    def get_plan_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=QualityPlan,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching plan model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class AcceptanceCriterionViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return AcceptanceCriterionUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-criteria', permission_classes=[IsAuthenticated])
    def fetch_criteria(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching acceptance criteria. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='gate', permission_classes=[IsAuthenticated])
    def gate(self, request):
        try:
            return Response(self.utils.gate(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error evaluating acceptance gate. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-criterion', permission_classes=[IsAuthenticated])
    def get_criterion(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching criterion {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching criterion. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-criterion', permission_classes=[IsAuthenticated])
    def create_criterion(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating criterion. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-criterion', permission_classes=[IsAuthenticated])
    def update_criterion(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating criterion {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='verify', permission_classes=[IsAuthenticated])
    def verify(self, request, pk=None):
        try:
            return Response(self.utils.verify(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error verifying criterion {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='waive', permission_classes=[IsAuthenticated])
    def waive(self, request, pk=None):
        try:
            return Response(self.utils.waive(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error waiving criterion {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-criterion', permission_classes=[IsAuthenticated])
    def delete_criterion(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete criterion: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting criterion {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting criterion. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-criterion-history', permission_classes=[IsAuthenticated])
    def get_criterion_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except AcceptanceCriterion.DoesNotExist:
            return Response({'error': f"Criterion not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching criterion history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching criterion history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-criterion-model-history', permission_classes=[IsAuthenticated])
    def get_criterion_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=AcceptanceCriterion,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching criterion model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class DefectViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return DefectUtils(self.request)
    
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
    @action(detail=False, methods=['GET'], url_path='fetch-defects', permission_classes=[IsAuthenticated])
    def fetch_defects(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching defects. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-defect', permission_classes=[IsAuthenticated])
    def get_defect(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Defect.DoesNotExist:
            return Response({'error': f"Defect not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching defect {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching defect. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-defect', permission_classes=[IsAuthenticated])
    def create_defect(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating defect. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-defect', permission_classes=[IsAuthenticated])
    def update_defect(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Defect.DoesNotExist:
            return Response({'error': f"Defect not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating defect {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'transition')
    @action(detail=True, methods=['POST'], url_path='transition', permission_classes=[IsAuthenticated])
    def transition(self, request, pk=None):
        try:
            return Response(self.utils.transition(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Defect.DoesNotExist:
            return Response({'error': f"Defect not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error transitioning defect {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-defect', permission_classes=[IsAuthenticated])
    def delete_defect(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Defect.DoesNotExist:
            return Response({'error': f"Defect not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete defect: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting defect {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting defect. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-defect-history', permission_classes=[IsAuthenticated])
    def get_defect_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Defect.DoesNotExist:
            return Response({'error': f"Defect not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching defect history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching defect history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-defect-model-history', permission_classes=[IsAuthenticated])
    def get_defect_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Defect,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching defect model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class InspectionPlanViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return InspectionPlanUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-plans', permission_classes=[IsAuthenticated])
    def fetch_plans(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching inspection plans. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-plan', permission_classes=[IsAuthenticated])
    def get_plan(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching inspection plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching inspection plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-plan', permission_classes=[IsAuthenticated])
    def create_plan(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating inspection plan. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-plan', permission_classes=[IsAuthenticated])
    def update_plan(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating inspection plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-plan', permission_classes=[IsAuthenticated])
    def delete_plan(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting inspection plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting inspection plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-items', permission_classes=[IsAuthenticated])
    def fetch_items(self, request, pk=None):
        try:
            return Response(self.utils.fetch_items(pk), status=STATUS.HTTP_200_OK)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching items {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-item', permission_classes=[IsAuthenticated])
    def add_item(self, request, pk=None):
        try:
            return Response(self.utils.add_item(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding item to {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-item', permission_classes=[IsAuthenticated])
    def update_item(self, request, pk=None):
        try:
            return Response(self.utils.update_item(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except InspectionItem.DoesNotExist:
            return Response({'error': f"Inspection item not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-item', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_item(pk)}, status=STATUS.HTTP_200_OK)
        except InspectionItem.DoesNotExist:
            return Response({'error': f"Inspection item not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-plan-history', permission_classes=[IsAuthenticated])
    def get_plan_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except InspectionPlan.DoesNotExist:
            return Response({'error': f"Inspection plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching plan history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-plan-model-history', permission_classes=[IsAuthenticated])
    def get_plan_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=InspectionPlan,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching plan model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class TestPlanViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return TestPlanUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-plans', permission_classes=[IsAuthenticated])
    def fetch_plans(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching test plans. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-plan', permission_classes=[IsAuthenticated])
    def get_plan(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching test plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching test plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-plan', permission_classes=[IsAuthenticated])
    def create_plan(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating test plan. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-plan', permission_classes=[IsAuthenticated])
    def update_plan(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating test plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-plan', permission_classes=[IsAuthenticated])
    def delete_plan(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting test plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting test plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-cases', permission_classes=[IsAuthenticated])
    def fetch_cases(self, request, pk=None):
        try:
            return Response(self.utils.fetch_cases(pk), status=STATUS.HTTP_200_OK)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching cases {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-case', permission_classes=[IsAuthenticated])
    def add_case(self, request, pk=None):
        try:
            return Response(self.utils.add_case(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding case to {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-case', permission_classes=[IsAuthenticated])
    def update_case(self, request, pk=None):
        try:
            return Response(self.utils.update_case(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except TestCase.DoesNotExist:
            return Response({'error': f"Test case not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating case {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-case', permission_classes=[IsAuthenticated])
    def delete_case(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_case(pk)}, status=STATUS.HTTP_200_OK)
        except TestCase.DoesNotExist:
            return Response({'error': f"Test case not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting case {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-plan-history', permission_classes=[IsAuthenticated])
    def get_plan_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except TestPlan.DoesNotExist:
            return Response({'error': f"Test plan not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching test plan history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-plan-model-history', permission_classes=[IsAuthenticated])
    def get_plan_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=TestPlan,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching test plan model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class InspectionViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return InspectionUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-inspections', permission_classes=[IsAuthenticated])
    def fetch_inspections(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching inspections. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-inspection', permission_classes=[IsAuthenticated])
    def get_inspection(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Inspection.DoesNotExist:
            return Response({'error': f"Inspection not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching inspection {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching inspection. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-inspection', permission_classes=[IsAuthenticated])
    def create_inspection(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating inspection. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-inspection', permission_classes=[IsAuthenticated])
    def update_inspection(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Inspection.DoesNotExist:
            return Response({'error': f"Inspection not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating inspection {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-inspection', permission_classes=[IsAuthenticated])
    def delete_inspection(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Inspection.DoesNotExist:
            return Response({'error': f"Inspection not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting inspection {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-inspection-history', permission_classes=[IsAuthenticated])
    def get_inspection_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Inspection.DoesNotExist:
            return Response({'error': f"Inspection not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching inspection history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-inspection-model-history', permission_classes=[IsAuthenticated])
    def get_inspection_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Inspection,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching inspection model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ChecklistViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return ChecklistUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-checklists', permission_classes=[IsAuthenticated])
    def fetch_checklists(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching checklists. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-checklist', permission_classes=[IsAuthenticated])
    def get_checklist(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching checklist {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching checklist. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-checklist', permission_classes=[IsAuthenticated])
    def create_checklist(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating checklist. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-checklist', permission_classes=[IsAuthenticated])
    def update_checklist(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating checklist {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-checklist', permission_classes=[IsAuthenticated])
    def delete_checklist(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: it has recorded runs."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting checklist {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting checklist. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-items', permission_classes=[IsAuthenticated])
    def fetch_items(self, request, pk=None):
        try:
            return Response(self.utils.fetch_items(pk), status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching checklist items {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='add-item', permission_classes=[IsAuthenticated])
    def add_item(self, request, pk=None):
        try:
            return Response(self.utils.add_item(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error adding checklist item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-item', permission_classes=[IsAuthenticated])
    def update_item(self, request, pk=None):
        try:
            return Response(self.utils.update_item(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ChecklistItem.DoesNotExist:
            return Response({'error': f"Checklist item not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating checklist item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-item', permission_classes=[IsAuthenticated])
    def delete_item(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete_item(pk)}, status=STATUS.HTTP_200_OK)
        except ChecklistItem.DoesNotExist:
            return Response({'error': f"Checklist item not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting checklist item {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'run')
    @action(detail=True, methods=['POST'], url_path='run', permission_classes=[IsAuthenticated])
    def run(self, request, pk=None):
        try:
            return Response(self.utils.run(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error running checklist {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='runs', permission_classes=[IsAuthenticated])
    def runs(self, request, pk=None):
        try:
            return Response(self.utils.fetch_runs(pk), status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching runs {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-run', permission_classes=[IsAuthenticated])
    def get_run(self, request, pk=None):
        try:
            return Response(self.utils.get_run(pk), status=STATUS.HTTP_200_OK)
        except ChecklistRun.DoesNotExist:
            return Response({'error': f"Checklist run not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching run {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-checklist-history', permission_classes=[IsAuthenticated])
    def get_checklist_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Checklist.DoesNotExist:
            return Response({'error': f"Checklist not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching checklist history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-checklist-model-history', permission_classes=[IsAuthenticated])
    def get_checklist_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Checklist,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching checklist model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class NCRViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return NCRUtils(self.request)
    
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
    @action(detail=False, methods=['GET'], url_path='fetch-ncrs', permission_classes=[IsAuthenticated])
    def fetch_ncrs(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching NCRs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-ncr', permission_classes=[IsAuthenticated])
    def get_ncr(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching NCR {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching NCR. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-ncr', permission_classes=[IsAuthenticated])
    def create_ncr(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating NCR. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-ncr', permission_classes=[IsAuthenticated])
    def update_ncr(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating NCR {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-disposition', permission_classes=[IsAuthenticated])
    def submit_disposition(self, request, pk=None):
        try:
            return Response(self.utils.submit_disposition(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting NCR disposition {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'close')
    @action(detail=True, methods=['POST'], url_path='close', permission_classes=[IsAuthenticated])
    def close(self, request, pk=None):
        try:
            return Response(self.utils.close(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error closing NCR {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-ncr', permission_classes=[IsAuthenticated])
    def delete_ncr(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting NCR {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-ncr-history', permission_classes=[IsAuthenticated])
    def get_ncr_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except NonConformanceReport.DoesNotExist:
            return Response({'error': f"NCR not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching NCR history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-ncr-model-history', permission_classes=[IsAuthenticated])
    def get_ncr_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=NonConformanceReport,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching NCR model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class CAPAViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return CAPAUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-capa', permission_classes=[IsAuthenticated])
    def fetch_capa(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching CAPA. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-capa', permission_classes=[IsAuthenticated])
    def get_capa(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except CorrectivePreventiveAction.DoesNotExist:
            return Response({'error': f"CAPA not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching CAPA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching CAPA. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-capa', permission_classes=[IsAuthenticated])
    def create_capa(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating CAPA. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-capa', permission_classes=[IsAuthenticated])
    def update_capa(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except CorrectivePreventiveAction.DoesNotExist:
            return Response({'error': f"CAPA not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating CAPA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='verify-effectiveness', permission_classes=[IsAuthenticated])
    def verify_effectiveness(self, request, pk=None):
        try:
            return Response(self.utils.verify_effectiveness(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except CorrectivePreventiveAction.DoesNotExist:
            return Response({'error': f"CAPA not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error verifying CAPA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-capa', permission_classes=[IsAuthenticated])
    def delete_capa(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except CorrectivePreventiveAction.DoesNotExist:
            return Response({'error': f"CAPA not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting CAPA {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-capa-history', permission_classes=[IsAuthenticated])
    def get_capa_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except CorrectivePreventiveAction.DoesNotExist:
            return Response({'error': f"CAPA not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching CAPA history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-capa-model-history', permission_classes=[IsAuthenticated])
    def get_capa_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=CorrectivePreventiveAction,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching CAPA model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class AuditFindingViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return AuditFindingUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-findings', permission_classes=[IsAuthenticated])
    def fetch_findings(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching audit findings. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-finding', permission_classes=[IsAuthenticated])
    def get_finding(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except AuditFinding.DoesNotExist:
            return Response({'error': f"Audit finding not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching audit finding {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching audit finding. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-finding', permission_classes=[IsAuthenticated])
    def create_finding(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating audit finding. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-finding', permission_classes=[IsAuthenticated])
    def update_finding(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AuditFinding.DoesNotExist:
            return Response({'error': f"Audit finding not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating audit finding {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        try:
            return Response(self.utils.submit(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AuditFinding.DoesNotExist:
            return Response({'error': f"Audit finding not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting audit finding {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-finding', permission_classes=[IsAuthenticated])
    def delete_finding(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except AuditFinding.DoesNotExist:
            return Response({'error': f"Audit finding not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting audit finding {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-finding-history', permission_classes=[IsAuthenticated])
    def get_finding_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except AuditFinding.DoesNotExist:
            return Response({'error': f"Audit finding not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching audit finding history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-finding-model-history', permission_classes=[IsAuthenticated])
    def get_finding_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=AuditFinding,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching audit finding model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class QualityKPIViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return QualityKPIUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-kpis', permission_classes=[IsAuthenticated])
    def fetch_kpis(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching quality KPIs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=False, methods=['POST'], url_path='compute', permission_classes=[IsAuthenticated])
    def compute(self, request):
        try:
            return Response(self.utils.compute(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error computing quality KPIs. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='cost-of-nonconformance', permission_classes=[IsAuthenticated])
    def cost_of_nonconformance(self, request):
        try:
            return Response(self.utils.cost_of_nonconformance(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching cost of non-conformance. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
