"""
Phase 10 · Chunk 5 — Insights, early-warning rules, executive summary.

``InsightUtils`` turns predictions into human-facing, explainable insights:
- ``evaluate_rules(prediction)`` — fire ``AIAlertRule``s against a fresh prediction →
  ``Insight(early_warning)`` + HRM notification, **deduplicated per scope/target/day**
  (SDD §6.4). Recommendations are advisory — applied through the owning engine.
- ``acknowledge / action / dismiss`` — manage an insight's lifecycle (audited).
- ``executive_summary(scope)`` — compose an explainable summary from the current
  active predictions + open insights for a scope.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from system_manager.utils.pagination_utils import Pagination

from ..models import Insight, Prediction
from ..models.ai import INSIGHT_STATUS_CHOICES
from ..common import build_object_history
from ..serializers.ai_serializer import InsightListSerializer, InsightDetailSerializer
from .utils import _BaseAIUtils
from .rules import evaluate_condition, prediction_values
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)

# Each target rolls up to an Insight category and a default recommended action.
TARGET_CATEGORY = {
    'completion_date': 'schedule', 'burn_rate': 'schedule',
    'overrun_prob': 'cost', 'cashflow': 'cash',
    'resource_shortage': 'resource', 'productivity': 'resource',
    'procurement_delay': 'procurement', 'risk_score': 'risk', 'defect_rate': 'quality',
}

RECOMMENDED_ACTIONS = {
    'completion_date': ['Review the critical path and apply a Phase-4 reschedule if needed.'],
    'overrun_prob': ['Review budget variance and trigger a Phase-3 rolling-forecast recompute.'],
    'resource_shortage': ['Review capacity vs demand; accept a Phase-2 reallocation recommendation.'],
    'procurement_delay': ['Expedite at-risk procurement; review vendor lead times.'],
    'cashflow': ['Review the time-phased cashflow plan and financing.'],
    'risk_score': ['Review top risks and mitigation responses (Phase 5).'],
    'burn_rate': ['Investigate stalled progress; rebaseline velocity expectations.'],
    'defect_rate': ['Reinforce QA/QC; open CAPA for recurring defect types (Phase 7).'],
    'productivity': ['Review utilisation and remove blockers to lift productivity.'],
}

ACTIVE_INSIGHT_STATUSES = ('new', 'acknowledged')


class InsightUtils(_BaseAIUtils):
    """Insight reads + lifecycle + rule-driven early warnings + summaries.
    Constructible request-free (Celery rule evaluation)."""

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        if static == "true":
            builder.add_choices("status",INSIGHT_STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        
        return builder.build()

    # ---------------- rule evaluation (request-free safe) ----------------
    def evaluate_rules(self, prediction):
        """
        Evaluate active ``AIAlertRule``s for the prediction's company+target; create a
        deduplicated ``Insight(early_warning)`` + notify recipients for each rule met.
        Returns the list of created insights (best-effort; never raises).
        """
        from ..models import AIAlertRule
        target = prediction.target
        values = prediction_values(prediction)
        rules = AIAlertRule.objects.filter(target=target, is_active=True)
        if prediction.company_id:
            rules = rules.filter(company_id=prediction.company_id)

        created = []
        for rule in rules:
            try:
                if not evaluate_condition(rule.condition, values):
                    continue
                insight = self._raise_early_warning(prediction, rule)
                if insight:
                    created.append(insight)
            except Exception as e:  # pragma: no cover - defensive: one bad rule can't block others
                logger.warning(f"Alert rule {rule.pk} eval failed for prediction {prediction.pk}: {e}")
        return created

    @transaction.atomic
    def _raise_early_warning(self, prediction, rule):
        target = prediction.target
        category = TARGET_CATEGORY.get(target, 'schedule')
        today = timezone.localdate()

        # Dedup: one early warning per scope + target + day.
        exists = Insight.objects.filter(
            scope_level=prediction.scope_level, scope_ref=prediction.scope_ref,
            insight_type='early_warning', linked_prediction__target=target,
            created_at__date=today).exists()
        if exists:
            return None

        explanation = prediction.explanation or {}
        narrative = explanation.get('narrative') or f"Early warning on {target}."
        insight = Insight.objects.create(
            scope_level=prediction.scope_level, scope_ref=prediction.scope_ref,
            company=prediction.company, insight_type='early_warning', category=category,
            severity=rule.severity, title=f"Early warning: {prediction.get_target_display()}",
            narrative=f"{narrative} Triggered rule: {rule.condition}.",
            drivers=explanation.get('drivers', []),
            recommended_actions=RECOMMENDED_ACTIONS.get(target, []),
            linked_prediction=prediction, status='new', confidence=prediction.confidence,
            generated_by=prediction.model_registry)

        self._notify(insight, rule)
        return insight

    @staticmethod
    def _notify(insight, rule):
        """Best-effort HRM notification to each recipient (never raises)."""
        from snapshot.models import EmployeeModelSnapshot
        from ..stakeholder_feature.notify import dispatch_notification
        link = (f"project-management/ai/insights/{insight.id}"
                f"?company_id={insight.company_id}")
        for ref in (rule.recipients or []):
            employee = EmployeeModelSnapshot.objects.filter(employee_id=ref).first()
            if not employee:
                continue
            dispatch_notification(
                recipient_employee=employee, title=insight.title,
                body=insight.narrative[:480], category='system', link=link,
                content_object=insight)

    # ---------------- reads ----------------
    def _scoped_qs(self):
        qs = Insight.objects.select_related('linked_prediction', 'company')
        if self.user_companies:
            qs = qs.filter(Q(company__in=self.user_companies) | Q(company__isnull=True))
        return qs

    def fetch(self):
        """``?scope=&scope_level=&type=&category=&severity=&status=`` (paginated)."""
        params = self.request.query_params
        qs = self._scoped_qs()
        scope_ref = params.get('scope') or params.get('scope_ref')
        if scope_ref:
            qs = qs.filter(scope_ref=scope_ref)
        for field, key in (('scope_level', 'scope_level'), ('insight_type', 'type'),
                           ('category', 'category'), ('severity', 'severity'), ('status', 'status')):
            val = params.get(key)
            if val:
                qs = qs.filter(**{field: val})
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(InsightListSerializer(page, many=True).data)

    def get(self, insight_id):
        obj = self._scoped_qs().filter(pk=insight_id).first()
        if not obj:
            raise Insight.DoesNotExist(f"Insight {insight_id} not found.")
        return InsightDetailSerializer(obj).data

    # ---------------- lifecycle ----------------
    @transaction.atomic
    def _transition(self, insight_id, new_status, verb):
        obj = self._scoped_qs().filter(pk=insight_id).first()
        if not obj:
            raise Insight.DoesNotExist(f"Insight {insight_id} not found.")
        old = self.audit_logger._get_instance_data(obj)
        obj.status = new_status
        obj.handled_by = self._current_employee()
        obj.handled_at = timezone.now()
        obj.save(update_fields=['status', 'handled_by', 'handled_at', 'updated_at'])
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Insight {verb}",
                  additional_context={'event': 'insight_' + verb, 'by': getattr(
                      self.request.user, 'employee_id', None) if self.request else None})
        return InsightDetailSerializer(obj).data

    def acknowledge(self, insight_id):
        return self._transition(insight_id, 'acknowledged', 'acknowledged')

    def action(self, insight_id):
        return self._transition(insight_id, 'actioned', 'actioned')

    def dismiss(self, insight_id):
        return self._transition(insight_id, 'dismissed', 'dismissed')

    # ---------------- executive summary ----------------
    def executive_summary(self):
        """Compose an explainable summary from the current active predictions + open
        insights for a scope: ``?scope_level=&scope=``."""
        params = self.request.query_params
        scope_level = params.get('scope_level', 'project')
        scope_ref = params.get('scope') or params.get('scope_ref')
        if not scope_ref:
            raise ValidationError("scope_ref is required.")

        preds = (Prediction.objects
                 .filter(scope_level=scope_level, scope_ref=scope_ref, status='active')
                 .order_by('target', '-as_of_date'))
        seen, latest = set(), []
        for p in preds:
            if p.target in seen:
                continue
            seen.add(p.target)
            latest.append(p)

        insights = self._scoped_qs().filter(
            scope_level=scope_level, scope_ref=scope_ref,
            status__in=ACTIVE_INSIGHT_STATUSES).order_by('-severity', '-created_at')[:20]

        lines = []
        pred_rows = []
        for p in latest:
            headline = (p.explanation or {}).get('narrative') or f"{p.get_target_display()} predicted."
            lines.append(f"- {p.get_target_display()}: {headline}")
            pred_rows.append({
                'target': p.target, 'predicted_value': p.predicted_value,
                'confidence': str(p.confidence) if p.confidence is not None else None,
                'as_of_date': p.as_of_date.isoformat() if p.as_of_date else None,
            })

        warnings = [i for i in insights if i.insight_type == 'early_warning']
        summary_text = (
            f"Executive summary for {scope_level} {scope_ref} "
            f"({len(latest)} active forecasts, {len(warnings)} open early warning(s)).\n"
            + "\n".join(lines)) if latest else (
            f"No active forecasts for {scope_level} {scope_ref} yet.")

        return {
            'scope_level': scope_level, 'scope_ref': scope_ref,
            'generated_at': timezone.now().isoformat(),
            'summary': summary_text,
            'predictions': pred_rows,
            'open_insights': InsightListSerializer(insights, many=True).data,
        }

    def history(self, insight_id):
        obj = self._scoped_qs().filter(pk=insight_id).first()
        if not obj:
            raise Insight.DoesNotExist(f"Insight {insight_id} not found.")
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title})
