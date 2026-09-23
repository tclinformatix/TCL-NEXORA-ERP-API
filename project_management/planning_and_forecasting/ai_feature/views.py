"""
Phase 10 · Chunk 1 — AI Forecast Engine thin ViewSets (config layer).

Each action parses the request, delegates to a ``*Utils`` method, and translates
exceptions to HTTP (mirrors ``report_feature/views.py``). Feature slug ``pf-ai`` —
``view`` + domain ``configure`` (feature sets / model registry / alert rules) and
``run`` (feature build / prediction — wired in later chunks).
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

from .utils import FeatureSetUtils, ForecastModelRegistryUtils, AIAlertRuleUtils
from .prediction_utils import PredictionUtils
from .insight_utils import InsightUtils
from .accuracy_utils import AccuracyUtils
from ..models import FeatureSet, ForecastModelRegistry, AIAlertRule, Prediction, Insight

import logging
logger = logging.getLogger(__name__)

FEATURE = 'pf-ai'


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


class FeatureSetViewSet(viewsets.ViewSet):
    """Feature-store definitions CRUD (configure)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return FeatureSetUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-feature-sets', permission_classes=[IsAuthenticated])
    def fetch_feature_sets(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching feature sets. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-feature-set', permission_classes=[IsAuthenticated])
    def get_feature_set(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except FeatureSet.DoesNotExist:
            return Response({'error': f"Feature set not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching feature set {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=False, methods=['POST'], url_path='create-feature-set', permission_classes=[IsAuthenticated])
    def create_feature_set(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating feature set. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-feature-set', permission_classes=[IsAuthenticated])
    def update_feature_set(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except FeatureSet.DoesNotExist:
            return Response({'error': f"Feature set not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating feature set {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['DELETE'], url_path='delete-feature-set', permission_classes=[IsAuthenticated])
    def delete_feature_set(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except FeatureSet.DoesNotExist:
            return Response({'error': f"Feature set not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: vectors reference this feature set. Deactivate it instead."},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting feature set {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'run')
    @action(detail=True, methods=['POST'], url_path='rebuild', permission_classes=[IsAuthenticated])
    def rebuild(self, request, pk=None):
        """Queue an async feature-vector rebuild for a scope: body ``{scope_ref, as_of?}``."""
        try:
            return Response(self.utils.rebuild(pk, request.data.copy()), status=STATUS.HTTP_202_ACCEPTED)
        except FeatureSet.DoesNotExist:
            return Response({'error': f"Feature set not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error queuing feature rebuild {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-feature-set-history', permission_classes=[IsAuthenticated])
    def get_feature_set_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except FeatureSet.DoesNotExist:
            return Response({'error': f"Feature set not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching feature set history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-feature-set-model-history', permission_classes=[IsAuthenticated])
    def get_feature_set_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=FeatureSet,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching feature set model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ForecastModelRegistryViewSet(viewsets.ViewSet):
    """Strategy selection per (target, company) — the statistical↔ML swap point."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return ForecastModelRegistryUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-registries', permission_classes=[IsAuthenticated])
    def fetch_registries(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching model registries. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-registry', permission_classes=[IsAuthenticated])
    def get_registry(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except ForecastModelRegistry.DoesNotExist:
            return Response({'error': f"Model registry not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching model registry {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=False, methods=['POST'], url_path='create-registry', permission_classes=[IsAuthenticated])
    def create_registry(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating model registry. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-registry', permission_classes=[IsAuthenticated])
    def update_registry(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ForecastModelRegistry.DoesNotExist:
            return Response({'error': f"Model registry not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating model registry {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['POST'], url_path='activate', permission_classes=[IsAuthenticated])
    def activate(self, request, pk=None):
        """Make this strategy active for its (target, company); audits the swap."""
        try:
            return Response(self.utils.activate(pk), status=STATUS.HTTP_200_OK)
        except ForecastModelRegistry.DoesNotExist:
            return Response({'error': f"Model registry not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error activating model registry {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['DELETE'], url_path='delete-registry', permission_classes=[IsAuthenticated])
    def delete_registry(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except ForecastModelRegistry.DoesNotExist:
            return Response({'error': f"Model registry not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting model registry {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-registry-history', permission_classes=[IsAuthenticated])
    def get_registry_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ForecastModelRegistry.DoesNotExist:
            return Response({'error': f"Model registry not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching model registry history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-registry-model-history', permission_classes=[IsAuthenticated])
    def get_registry_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ForecastModelRegistry,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching model registry model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class AIAlertRuleViewSet(viewsets.ViewSet):
    """Company-scoped early-warning rule CRUD (configure)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return AIAlertRuleUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-alert-rules', permission_classes=[IsAuthenticated])
    def fetch_alert_rules(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching alert rules. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-alert-rule', permission_classes=[IsAuthenticated])
    def get_alert_rule(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except AIAlertRule.DoesNotExist:
            return Response({'error': f"AI alert rule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching alert rule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=False, methods=['POST'], url_path='create-alert-rule', permission_classes=[IsAuthenticated])
    def create_alert_rule(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating alert rule. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-alert-rule', permission_classes=[IsAuthenticated])
    def update_alert_rule(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except AIAlertRule.DoesNotExist:
            return Response({'error': f"AI alert rule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating alert rule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'configure')
    @action(detail=True, methods=['DELETE'], url_path='delete-alert-rule', permission_classes=[IsAuthenticated])
    def delete_alert_rule(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except AIAlertRule.DoesNotExist:
            return Response({'error': f"AI alert rule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting alert rule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-alert-rule-history', permission_classes=[IsAuthenticated])
    def get_alert_rule_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except AIAlertRule.DoesNotExist:
            return Response({'error': f"AI alert rule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching alert rule history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-alert-rule-model-history', permission_classes=[IsAuthenticated])
    def get_alert_rule_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=AIAlertRule,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching alert rule model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class PredictionViewSet(viewsets.ViewSet):
    """Prediction trend reads + async prediction runs (advisory, immutable)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return PredictionUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching predictions utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='predictions', permission_classes=[IsAuthenticated])
    def predictions(self, request):
        """Trend list: ``?target=&scope=&scope_level=&status=&as_of=``."""
        try:
            return Response(self.utils.predictions(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching predictions. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-prediction', permission_classes=[IsAuthenticated])
    def get_prediction(self, request, pk=None):
        """Prediction detail + explanation (drivers/narrative/bounds/coverage)."""
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except Prediction.DoesNotExist:
            return Response({'error': f"Prediction not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching prediction {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'run')
    @action(detail=False, methods=['POST'], url_path='predict', permission_classes=[IsAuthenticated])
    def predict(self, request):
        """Queue a prediction run (async): body ``{target, scope_ref, scope_level?, company_id?, as_of?}``."""
        try:
            return Response(self.utils.queue(request.data.copy()), status=STATUS.HTTP_202_ACCEPTED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error queuing prediction. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='accuracy', permission_classes=[IsAuthenticated])
    def accuracy(self, request):
        """Model accuracy / drift records: ``?target=&model=``."""
        try:
            return Response(AccuracyUtils(self.request).accuracy(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching accuracy. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-prediction-history', permission_classes=[IsAuthenticated])
    def get_prediction_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Prediction.DoesNotExist:
            return Response({'error': f"Prediction not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching prediction history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-prediction-model-history', permission_classes=[IsAuthenticated])
    def get_prediction_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Prediction,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching prediction model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class InsightViewSet(viewsets.ViewSet):
    """Insights / early warnings: read, lifecycle, and executive summary."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return InsightUtils(self.request)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utils(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching insights utils. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='insights', permission_classes=[IsAuthenticated])
    def insights(self, request):
        """``?scope=&scope_level=&type=&category=&severity=&status=``."""
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching insights. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-insight', permission_classes=[IsAuthenticated])
    def get_insight(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except Insight.DoesNotExist:
            return Response({'error': f"Insight not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching insight {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['POST'], url_path='acknowledge', permission_classes=[IsAuthenticated])
    def acknowledge(self, request, pk=None):
        return self._lifecycle('acknowledge', pk)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['POST'], url_path='action', permission_classes=[IsAuthenticated])
    def action_insight(self, request, pk=None):
        return self._lifecycle('action', pk)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['POST'], url_path='dismiss', permission_classes=[IsAuthenticated])
    def dismiss(self, request, pk=None):
        return self._lifecycle('dismiss', pk)

    def _lifecycle(self, verb, pk):
        try:
            return Response(getattr(self.utils, verb)(pk), status=STATUS.HTTP_200_OK)
        except Insight.DoesNotExist:
            return Response({'error': f"Insight not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error on insight {verb} {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='executive-summary', permission_classes=[IsAuthenticated])
    def executive_summary(self, request):
        """Composed explainable summary for a scope: ``?scope_level=&scope=``."""
        try:
            return Response(self.utils.executive_summary(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error composing executive summary. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-insight-history', permission_classes=[IsAuthenticated])
    def get_insight_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Insight.DoesNotExist:
            return Response({'error': f"Insight not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching insight history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-insight-model-history', permission_classes=[IsAuthenticated])
    def get_insight_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=Insight,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching insight model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
