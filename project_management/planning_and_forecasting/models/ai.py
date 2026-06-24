"""
Planning & Forecasting — Phase 10 AI Forecast Engine models.

The AI layer is the differentiating intelligence layer. It **consumes the facts
every prior engine already materialised** (Phases 1-9 snapshots/query services) into
a decoupled **feature store**, runs a **strategy** per metric/company to produce
**point-in-time, immutable, explainable** ``Prediction`` rows, and surfaces
human-facing ``Insight`` narratives + early warnings. It is **statistical-first**
behind a uniform strategy interface so an ML model can slot in later **with no
schema/API change** (SDD §12).

Cardinal rules (SDD §6):
- Predictions are **advisory** — they never auto-mutate plans.
- Feature vectors and predictions are **point-in-time** (``as_of_date``) and
  **immutable**; new runs *supersede* (not overwrite) prior rows → full forecast
  trend + accuracy history.
- Strategy selection is config (``ForecastModelRegistry``); switching strategies is
  audited governance.
- Cross-module reads degrade gracefully: missing inputs lower confidence and are
  flagged in the explanation, never silently dropped.

Part 1 (Chunk 1) ships all seven tables; the FeatureBuilder, strategies, prediction
service, insights and accuracy loop are layered on in later chunks against this
schema (avoids migration churn from the interlinked FKs).
"""

import uuid

from django.db import models
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

from .dashboard import SCOPE_LEVEL_CHOICES


# The nine prediction targets (each maps to a FeatureSet.target + a ForecastStrategy).
TARGET_CHOICES = (
    ('completion_date', 'Completion Date'),
    ('overrun_prob', 'Budget-Overrun Probability'),
    ('resource_shortage', 'Resource Shortage'),
    ('procurement_delay', 'Procurement Delay'),
    ('cashflow', 'Cash-flow Projection'),
    ('risk_score', 'Risk Score'),
    ('burn_rate', 'Burn Rate'),
    ('defect_rate', 'Defect Rate'),
    ('productivity', 'Productivity'),
)

STRATEGY_KIND_CHOICES = (
    ('statistical', 'Statistical'),
    ('ml', 'Machine Learning'),
)

PREDICTION_STATUS_CHOICES = (
    ('active', 'Active'),
    ('superseded', 'Superseded'),
)

INSIGHT_TYPE_CHOICES = (
    ('early_warning', 'Early Warning'),
    ('recommendation', 'Recommendation'),
    ('summary', 'Summary'),
    ('anomaly', 'Anomaly'),
)

INSIGHT_CATEGORY_CHOICES = (
    ('schedule', 'Schedule'),
    ('cost', 'Cost'),
    ('resource', 'Resource'),
    ('procurement', 'Procurement'),
    ('cash', 'Cash'),
    ('risk', 'Risk'),
    ('quality', 'Quality'),
)

SEVERITY_CHOICES = (
    ('info', 'Info'),
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
    ('critical', 'Critical'),
)

INSIGHT_STATUS_CHOICES = (
    ('new', 'New'),
    ('acknowledged', 'Acknowledged'),
    ('actioned', 'Actioned'),
    ('dismissed', 'Dismissed'),
    ('expired', 'Expired'),
)

ALERT_CHANNEL_CHOICES = (
    ('in_app', 'In-app'),
    ('email', 'Email'),
    ('hrm', 'HRM'),
)


class FeatureSet(models.Model):
    """
    A declarative feature definition for one prediction target. ``feature_schema``
    declares the features and the **source service** each is collected from (Phase
    1-9 facts) — the FeatureBuilder reads it to materialise ``FeatureVector`` rows.
    Global (not company-scoped), like ``ReportDefinition``; governed under
    ``pf-ai.configure``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=80, unique=True, help_text="Stable feature-set key, e.g. completion_date_project")
    name = models.CharField(max_length=200)
    target = models.CharField(choices=TARGET_CHOICES, max_length=30)
    scope_level = models.CharField(choices=SCOPE_LEVEL_CHOICES, max_length=15, default='project')
    feature_schema = models.JSONField(
        default=dict, blank=True,
        help_text="Declares features + their source service: {feature: {source, path, kind}}")
    refresh_cron = models.CharField(
        max_length=100, null=True, blank=True,
        help_text="Optional 5-field crontab for scheduled feature rebuilds")
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_feature_sets')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Feature Set"
        verbose_name_plural = "Feature Sets"
        ordering = ['target', 'code']
        indexes = [
            models.Index(fields=['target', 'is_active']),
            models.Index(fields=['code']),
        ]

    def __str__(self):
        return f"{self.code} [{self.target}]"


class FeatureVector(models.Model):
    """
    A materialised, point-in-time set of computed feature values for one scope —
    the **ML-training-ready store**. ``features`` is auto-collected from existing
    module facts (no manual entry); ``label`` is the actual outcome, filled later
    when actuals arrive (training/eval). Immutable: a rebuild for a new
    ``(feature_set, scope_ref, as_of_date)`` upserts; history accrues by date.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    feature_set = models.ForeignKey(
        FeatureSet, on_delete=models.CASCADE, related_name='vectors')
    scope_ref = models.CharField(max_length=64, help_text="ID/code of the scope entity")
    as_of_date = models.DateField()

    features = models.JSONField(default=dict, help_text="Computed feature values (auto-collected)")
    label = models.JSONField(
        null=True, blank=True, help_text="Actual outcome (filled later for training/eval)")

    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Feature Vector"
        verbose_name_plural = "Feature Vectors"
        ordering = ['-as_of_date']
        unique_together = [['feature_set', 'scope_ref', 'as_of_date']]
        indexes = [
            models.Index(fields=['feature_set', 'scope_ref', 'as_of_date']),
        ]

    def __str__(self):
        return f"FeatureVector {self.feature_set_id}:{self.scope_ref} @ {self.as_of_date}"


class ForecastModelRegistry(models.Model):
    """
    Which strategy is **active** per ``(target, company)`` — the swap point. A null
    ``company`` is the global default. Switching statistical→ML is just inserting a
    new active row (``strategy_kind='ml'``, ``strategy_code='ml:<name>'``) — **no
    schema change**. ``metrics`` holds backtest accuracy (mae/mape/brier) fed by the
    accuracy loop. Unique-active ``(target, company)`` is enforced in
    ``ForecastModelRegistryUtils.activate`` (transactional deactivate-then-activate).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    target = models.CharField(choices=TARGET_CHOICES, max_length=30)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='forecast_model_registries',
        help_text="Null = global default for this target")
    strategy_code = models.CharField(
        max_length=60, help_text="e.g. moving_average, holt_trend, evm_cpi, monte_carlo, ml:<name>")
    strategy_kind = models.CharField(choices=STRATEGY_KIND_CHOICES, max_length=15, default='statistical')
    params = models.JSONField(default=dict, blank=True)
    version = models.CharField(max_length=20, default='v1')
    is_active = models.BooleanField(default=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    activated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='activated_model_registries')
    metrics = models.JSONField(
        default=dict, blank=True, help_text="Backtest accuracy {mae, mape, brier, ...}")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Forecast Model Registry"
        verbose_name_plural = "Forecast Model Registries"
        ordering = ['target', 'company', '-activated_at']
        indexes = [
            models.Index(fields=['target', 'company', 'is_active']),
        ]

    def __str__(self):
        scope = self.company_id or 'global'
        return f"Registry {self.target}/{scope} → {self.strategy_code} [{'active' if self.is_active else 'inactive'}]"


class Prediction(models.Model):
    """
    A point prediction (time-series of forecasts). ``predicted_value`` carries the
    target-shaped result (date / probability / amount / distribution);
    ``explanation`` carries the mandatory drivers + narrative (SDD §5). Immutable —
    a new run for the same ``(target, scope, as_of_date)`` marks the prior row
    ``superseded`` so the full forecast trend + accuracy history is preserved.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    target = models.CharField(choices=TARGET_CHOICES, max_length=30)
    scope_level = models.CharField(choices=SCOPE_LEVEL_CHOICES, max_length=15)
    scope_ref = models.CharField(max_length=64)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='ai_predictions')
    model_registry = models.ForeignKey(
        ForecastModelRegistry, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='predictions')

    predicted_value = models.JSONField(default=dict, help_text="Target-shaped result (date/prob/amount/distribution)")
    confidence = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    lower_bound = models.JSONField(null=True, blank=True)
    upper_bound = models.JSONField(null=True, blank=True)
    as_of_date = models.DateField()
    horizon_date = models.DateField(null=True, blank=True)
    inputs_ref = models.ForeignKey(
        FeatureVector, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='predictions')
    explanation = models.JSONField(
        default=dict, blank=True, help_text="{drivers, narrative, confidence, bounds, coverage}")
    status = models.CharField(choices=PREDICTION_STATUS_CHOICES, max_length=12, default='active')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Prediction"
        verbose_name_plural = "Predictions"
        ordering = ['-as_of_date', '-created_at']
        indexes = [
            models.Index(fields=['target', 'scope_ref', 'as_of_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"Prediction {self.target}:{self.scope_ref} @ {self.as_of_date} [{self.status}]"


class Insight(models.Model):
    """
    Human-facing, explainable narrative + recommendation. Early warnings fire from
    ``AIAlertRule`` evaluation on a fresh prediction; recommendations/summaries are
    composed from predictions + drivers. ``recommended_actions`` propose changes a
    user applies through the owning engine (never auto-applied here).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_level = models.CharField(choices=SCOPE_LEVEL_CHOICES, max_length=15)
    scope_ref = models.CharField(max_length=64)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='ai_insights')
    insight_type = models.CharField(choices=INSIGHT_TYPE_CHOICES, max_length=20)
    category = models.CharField(choices=INSIGHT_CATEGORY_CHOICES, max_length=15)
    severity = models.CharField(choices=SEVERITY_CHOICES, max_length=10, default='info')
    title = models.CharField(max_length=200)
    narrative = models.TextField(help_text="Explainable plain-language reasoning")
    drivers = models.JSONField(default=list, blank=True, help_text="Top contributing factors")
    recommended_actions = models.JSONField(default=list, blank=True)
    linked_prediction = models.ForeignKey(
        Prediction, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='insights')

    # Generic deep-link to any owning entity (schedule, budget, risk, ...).
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    object_id = models.CharField(max_length=64, null=True, blank=True)
    linked_entity = GenericForeignKey('content_type', 'object_id')

    status = models.CharField(choices=INSIGHT_STATUS_CHOICES, max_length=15, default='new')
    confidence = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    generated_by = models.ForeignKey(
        ForecastModelRegistry, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='insights')

    handled_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='handled_ai_insights')
    handled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Insight"
        verbose_name_plural = "Insights"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['scope_level', 'scope_ref']),
            models.Index(fields=['insight_type', 'severity', 'status']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"Insight [{self.insight_type}/{self.severity}] {self.title}"


class PredictionAccuracy(models.Model):
    """
    Backtesting / model monitoring. Written when actuals materialise (label on the
    feeding ``FeatureVector``): compare predicted vs actual → ``error_metric``
    (abs_error/pct_error/hit). Feeds ``ForecastModelRegistry.metrics`` and drives
    drift alerts. Immutable, time-stamped.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    target = models.CharField(choices=TARGET_CHOICES, max_length=30)
    model_registry = models.ForeignKey(
        ForecastModelRegistry, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='accuracy_records')
    prediction = models.ForeignKey(
        Prediction, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='accuracy_records')
    scope_ref = models.CharField(max_length=64)
    predicted_value = models.JSONField(default=dict)
    actual_value = models.JSONField(default=dict)
    error_metric = models.JSONField(default=dict, help_text="{abs_error, pct_error, hit}")
    evaluated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Prediction Accuracy"
        verbose_name_plural = "Prediction Accuracy Records"
        ordering = ['-evaluated_at']
        indexes = [
            models.Index(fields=['target', 'scope_ref']),
        ]

    def __str__(self):
        return f"Accuracy {self.target}:{self.scope_ref} @ {self.evaluated_at}"


class AIAlertRule(models.Model):
    """
    Configurable early-warning threshold. When ``condition`` is met on a fresh
    prediction (e.g. ``{"metric": "overrun_prob", "op": ">", "value": 0.6}``) an
    ``Insight(early_warning)`` is raised and recipients notified — deduplicated per
    scope/target/day. Governed under ``pf-ai.configure``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='ai_alert_rules')
    name = models.CharField(max_length=200, null=True, blank=True)
    target = models.CharField(choices=TARGET_CHOICES, max_length=30)
    condition = models.JSONField(default=dict, help_text="{metric, op, value} on the prediction payload")
    severity = models.CharField(choices=SEVERITY_CHOICES, max_length=10, default='high')
    recipients = models.JSONField(
        default=list, blank=True, help_text="Employee refs to notify")
    channel = models.CharField(choices=ALERT_CHANNEL_CHOICES, max_length=10, default='hrm')
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_ai_alert_rules')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "AI Alert Rule"
        verbose_name_plural = "AI Alert Rules"
        ordering = ['company', 'target']
        indexes = [
            models.Index(fields=['company', 'target', 'is_active']),
        ]

    def __str__(self):
        return f"AlertRule {self.target} [{self.severity}] (company {self.company_id})"
