from system_manager.utils.metadata_builder import MetadataBuilder
"""
Phase 10 · Chunk 4 — Prediction generation service.

``PredictionUtils`` turns a (target, scope) request into a persisted, immutable,
explainable ``Prediction``:

    resolve active strategy (ForecastModelRegistry) →
    read/build the FeatureVector (auto-collected) →
    strategy.predict → persist Prediction (superseding the prior active row).

Predictions are **advisory** — they never mutate plans (SDD §6.1). They are
**point-in-time and immutable**: a new run for the same (target, scope, as_of_date)
marks the prior active row ``superseded`` so the forecast trend + accuracy history is
preserved (SDD §6.2). The request path only *queues* a run (async, Celery); reads
return stored predictions.
"""

from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from system_manager.utils.pagination_utils import Pagination
from ..models.ai import (TARGET_CHOICES)
from ..models import Prediction, FeatureSet, FeatureVector
from ..common import build_object_history
from ..serializers.ai_serializer import PredictionListSerializer, PredictionDetailSerializer
from .utils import _BaseAIUtils
from .seeding import feature_set_code
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

VALID_TARGETS = {
    'completion_date', 'overrun_prob', 'resource_shortage', 'procurement_delay',
    'cashflow', 'risk_score', 'burn_rate', 'defect_rate', 'productivity',
}


class PredictionUtils(_BaseAIUtils):
    """Generate + read predictions. Constructible request-free (Celery)."""

    # ---------------- core generation (request-free safe) ----------------
    @transaction.atomic
    def run_prediction(self, target, scope_ref, scope_level='project', company=None, as_of=None):
        """
        Produce + persist one ``Prediction`` for (target, scope). Auto-collects the
        FeatureVector first (the user enters nothing). Supersedes the prior active
        prediction for the same (target, scope_level, scope_ref). Returns the row.
        """
        from .feature_builder import FeatureBuilder
        from .strategy_resolver import StrategyResolver
        from ..engine_core.ml.adapter import MLNotImplemented

        if target not in VALID_TARGETS:
            raise ValidationError(f"Unknown target '{target}'.")
        as_of = as_of or timezone.localdate()

        feature_set = FeatureSet.objects.filter(
            code=feature_set_code(target, scope_level), is_active=True).first()
        if not feature_set:
            raise ValidationError(
                f"No active feature set for target '{target}' at scope '{scope_level}'.")

        # Auto-collect (idempotent) — never a manual entry.
        vector = FeatureBuilder(feature_set).build(scope_ref, as_of=as_of)

        resolved = StrategyResolver.resolve(target, company)
        try:
            output = resolved.predict(vector.features)
        except MLNotImplemented as e:
            # ML seam not wired — surface as a clear validation error, not a 500.
            raise ValidationError(str(e))

        # Supersede the prior active prediction(s) for this scope+target.
        (Prediction.objects
         .filter(target=target, scope_level=scope_level, scope_ref=scope_ref, status='active')
         .update(status='superseded'))

        horizon = None
        pv_date = (output.predicted_value or {}).get('date')
        if pv_date:
            try:
                horizon = date.fromisoformat(pv_date)
            except (TypeError, ValueError):
                horizon = None

        prediction = Prediction.objects.create(
            target=target, scope_level=scope_level, scope_ref=scope_ref, company=company,
            model_registry=resolved.registry,
            predicted_value=output.predicted_value, confidence=output.confidence,
            lower_bound=output.lower_bound, upper_bound=output.upper_bound,
            as_of_date=as_of, horizon_date=horizon, inputs_ref=vector,
            explanation=output.explanation, status='active')

        duration_meta = {'event': 'prediction_run', 'target': target, 'scope_ref': scope_ref,
                         'model': resolved.strategy_code,
                         'registry_id': str(resolved.registry.id) if resolved.registry else None}
        self._log('GENERATE', prediction, operation="Prediction run",
                  additional_context=duration_meta)
        return prediction

    # ---------------- request-facing async queue ----------------
    def queue(self, payload):
        """
        Validate + enqueue an async prediction run. Returns a queued descriptor (the
        view answers 202). The worker calls :meth:`run_prediction`.
        """
        target = (payload.get('target') or '').strip()
        if target not in VALID_TARGETS:
            raise ValidationError(f"'target' is required and must be one of {sorted(VALID_TARGETS)}.")
        scope_ref = (payload.get('scope_ref') or payload.get('scope') or '').strip()
        if not scope_ref:
            raise ValidationError("scope_ref is required.")
        scope_level = (payload.get('scope_level') or 'project').strip()
        as_of = payload.get('as_of')

        company = None
        company_id = payload.get('company_id') or payload.get('company')
        if company_id:
            company = self._resolve_company(company_id)

        from ..tasks import predict_task

        def _enqueue():
            predict_task.delay(target, scope_ref, scope_level,
                               company.pk if company else None, as_of)
        transaction.on_commit(_enqueue)
        return {'queued': True, 'target': target, 'scope_level': scope_level,
                'scope_ref': scope_ref, 'as_of': as_of}

    # ---------------- reads ----------------
    def _scoped_qs(self):
        qs = Prediction.objects.select_related('model_registry', 'company')
        if self.user_companies:
            qs = qs.filter(Q(company__in=self.user_companies) | Q(company__isnull=True))
        return qs
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` -> choices and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('target_choices', TARGET_CHOICES)
            builder.add_companies(self.user_companies)
        return builder.build()

    def predictions(self):
        """Trend list: ``?target=&scope=&scope_level=&status=&as_of=`` (paginated)."""
        params = self.request.query_params
        qs = self._scoped_qs()
        target = params.get('target')
        if target:
            qs = qs.filter(target=target)
        scope_ref = params.get('scope') or params.get('scope_ref')
        if scope_ref:
            qs = qs.filter(scope_ref=scope_ref)
        scope_level = params.get('scope_level')
        if scope_level:
            qs = qs.filter(scope_level=scope_level)
        status_f = params.get('status')
        if status_f:
            qs = qs.filter(status=status_f)
        as_of = params.get('as_of')
        if as_of:
            qs = qs.filter(as_of_date=as_of)
        qs = qs.order_by('-as_of_date', '-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(PredictionListSerializer(page, many=True).data)

    def get(self, prediction_id):
        obj = self._scoped_qs().filter(pk=prediction_id).first()
        if not obj:
            raise Prediction.DoesNotExist(f"Prediction {prediction_id} not found.")
        return PredictionDetailSerializer(obj).data

    def history(self, prediction_id):
        obj = self._scoped_qs().filter(pk=prediction_id).first()
        if not obj:
            raise Prediction.DoesNotExist(f"Prediction {prediction_id} not found.")
        return build_object_history(obj, {'id': str(obj.id), 'target': obj.target,
                                          'scope_ref': obj.scope_ref})
