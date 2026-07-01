"""
Phase 10 · Chunk 6 — Accuracy / drift loop.

Closes the loop: when an actual outcome is known (a ``label`` on the prediction's
feeding ``FeatureVector``, or passed explicitly), compare predicted vs actual →
persist an immutable ``PredictionAccuracy``, refresh the model registry's rolling
``metrics``, and — on sustained drift — raise a **model-health Insight** to the PMO
(SDD §6.5). Predictions stay immutable; accuracy accrues over time.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from system_manager.utils.pagination_utils import Pagination

from ..models import Prediction, PredictionAccuracy, Insight
from ..serializers.ai_serializer import PredictionAccuracySerializer
from ..engine_core.forecasting import accuracy as accuracy_engine
from .utils import _BaseAIUtils
from .insight_utils import TARGET_CATEGORY

import logging
logger = logging.getLogger(__name__)


class AccuracyUtils(_BaseAIUtils):
    """Evaluate prediction accuracy + drift. Constructible request-free (Celery)."""

    @transaction.atomic
    def record_for_prediction(self, prediction, actual_value=None):
        """
        Compare a prediction against its actual (explicit ``actual_value`` or the
        label on its FeatureVector) → persist one PredictionAccuracy (idempotent),
        refresh registry metrics, and drift-check. Returns the row or None (no actual).
        """
        actual = actual_value
        if actual is None and prediction.inputs_ref_id:
            actual = prediction.inputs_ref.label
        if not actual:
            return None
        if PredictionAccuracy.objects.filter(prediction=prediction).exists():
            return None  # idempotent — already evaluated

        err = accuracy_engine.compute_error(prediction.target, prediction.predicted_value, actual)
        row = PredictionAccuracy.objects.create(
            target=prediction.target, model_registry=prediction.model_registry,
            prediction=prediction, scope_ref=prediction.scope_ref,
            predicted_value=prediction.predicted_value, actual_value=actual, error_metric=err)

        if prediction.model_registry_id:
            self._refresh_registry_metrics(prediction.model_registry)
        return row

    def _refresh_registry_metrics(self, registry):
        rows = PredictionAccuracy.objects.filter(model_registry=registry)
        agg = accuracy_engine.aggregate_metrics([r.error_metric or {} for r in rows])
        registry.metrics = agg
        registry.save(update_fields=['metrics', 'updated_at'])
        if accuracy_engine.is_drift(agg):
            self._raise_drift_insight(registry, agg)

    @transaction.atomic
    def _raise_drift_insight(self, registry, agg):
        today = timezone.localdate()
        exists = Insight.objects.filter(
            insight_type='anomaly', generated_by=registry,
            created_at__date=today).exists()
        if exists:
            return None
        return Insight.objects.create(
            scope_level='company', scope_ref=str(registry.company_id or 'global'),
            company=registry.company, insight_type='anomaly',
            category=TARGET_CATEGORY.get(registry.target, 'schedule'), severity='high',
            title=f"Model drift: {registry.get_target_display()}",
            narrative=(f"Forecast model '{registry.strategy_code}' for {registry.target} is "
                       f"drifting: hit-rate {agg.get('hit_rate')} over {agg.get('n')} samples. "
                       "Review the strategy / consider re-fitting."),
            drivers=[{'factor': 'hit_rate', 'value': agg.get('hit_rate'), 'direction': 'down',
                      'impact': 'accuracy below threshold'}],
            recommended_actions=['Review ForecastModelRegistry strategy for this target.'],
            status='new', generated_by=registry)

    # ---------------- reads ----------------
    def accuracy(self):
        """``?target=&model=`` accuracy records (company-scoped via the prediction)."""
        params = self.request.query_params
        qs = PredictionAccuracy.objects.select_related('model_registry', 'prediction')
        if self.user_companies:
            qs = qs.filter(Q(prediction__company__in=self.user_companies) |
                           Q(prediction__company__isnull=True) | Q(prediction__isnull=True))
        target = params.get('target')
        if target:
            qs = qs.filter(target=target)
        model = params.get('model') or params.get('model_registry')
        if model:
            qs = qs.filter(model_registry_id=model)
        qs = qs.order_by('-evaluated_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(PredictionAccuracySerializer(page, many=True).data)
