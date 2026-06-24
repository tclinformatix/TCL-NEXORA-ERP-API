"""
Planning & Forecasting — Phase 8 Dashboard Engine models.

The dashboard layer is a thin **read model + config**: it never owns a KPI's
truth, it *aggregates* the materialised facts and query services of Phases 1-7
(``ForecastSnapshot``, ``BudgetVariance``/``RollingForecast``,
``ResourceUtilisationFact``, ``QualityKPISnapshot``, risk exposure) into a single
``DashboardKPISnapshot`` per scope, and renders configurable cockpits.

Part 1 ships the two foundational tables:
- ``DashboardKPISnapshot`` — the central materialised cockpit state per scope.
- ``KPIThresholdConfig``    — per-company RAG thresholds so health is configurable.

``DashboardDefinition`` / ``DashboardWidget`` (configurable layouts) arrive in a
later part in this same models module.

Design rule (SDD §10): *aggregation, not duplication* — every number originates in
an engine's fact/query service; the dashboard only assembles, rolls up, and rags.
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.model_utils import ModelSettings


SCOPE_LEVEL_CHOICES = (
    ('portfolio', 'Portfolio'),
    ('program', 'Program'),
    ('project', 'Project'),
    ('department', 'Department'),
    ('company', 'Company'),
)

HEALTH_CHOICES = (
    ('green', 'Green'),
    ('amber', 'Amber'),
    ('red', 'Red'),
)

THRESHOLD_DIRECTION_CHOICES = (
    ('higher_better', 'Higher is better'),
    ('lower_better', 'Lower is better'),
)


class DashboardKPISnapshot(models.Model):
    """
    Central materialised read model — the current dashboard state for one scope
    (portfolio / program / project / department / company) as of a date. Refreshed
    by Celery on a schedule and on key events; the latest row per scope is the
    live cockpit. ``kpis`` carries the full bundle (schedule/cost/cash/resource/
    risk/quality/portfolio) so dashboards and reports read identical numbers.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_level = models.CharField(choices=SCOPE_LEVEL_CHOICES, max_length=15)
    scope_ref = models.CharField(max_length=64, help_text="ID/code of the scope entity")
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='dashboard_kpi_snapshots')
    as_of_date = models.DateField()

    kpis = models.JSONField(default=dict, help_text="Full KPI bundle keyed by domain")
    health = models.CharField(choices=HEALTH_CHOICES, max_length=10, default='green')
    health_breakdown = models.JSONField(
        default=dict, help_text="Per-domain sub-RAGs {schedule,cost,risk,quality,resource}")
    source_versions = models.JSONField(
        default=dict, blank=True, help_text="Which baselines/snapshots fed this row (traceability)")

    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Dashboard KPI Snapshot"
        verbose_name_plural = "Dashboard KPI Snapshots"
        ordering = ['-as_of_date']
        unique_together = [['scope_level', 'scope_ref', 'as_of_date']]
        indexes = [
            models.Index(fields=['company', 'scope_level', 'as_of_date']),
            models.Index(fields=['scope_level', 'scope_ref']),
        ]

    def __str__(self):
        return f"DashboardKPISnapshot {self.scope_level}:{self.scope_ref} @ {self.as_of_date} [{self.health}]"


class KPIThresholdConfig(models.Model):
    """
    Per-company RAG thresholds for a KPI metric, so composite/sub-RAG health is
    configurable rather than hard-coded. ``green_max``/``amber_max`` are ordered
    boundaries interpreted by ``direction``:

    - ``lower_better``  → green if value ≤ green_max, amber if value ≤ amber_max, else red.
      (e.g. rework_pct, overallocation_count — green_max < amber_max.)
    - ``higher_better`` → green if value ≥ green_max, amber if value ≥ amber_max, else red.
      (e.g. spi, cpi, first_pass_yield — green_max > amber_max.)

    With no config row the engine falls back to built-in defaults
    (``engine_core.dashboard.health.DEFAULT_THRESHOLDS``).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='kpi_threshold_configs')
    metric_code = models.CharField(max_length=50, help_text="Canonical KPI key, e.g. spi, cpi, first_pass_yield")
    green_max = models.DecimalField(max_digits=18, decimal_places=4)
    amber_max = models.DecimalField(max_digits=18, decimal_places=4)
    direction = models.CharField(
        choices=THRESHOLD_DIRECTION_CHOICES, max_length=15, default='higher_better')
    applies_to = models.CharField(
        choices=SCOPE_LEVEL_CHOICES, max_length=15, null=True, blank=True,
        help_text="Scope level this threshold applies to; null = all levels")
    is_default = models.BooleanField(default=False)
    description = models.CharField(max_length=200, null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_kpi_thresholds')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "KPI Threshold Config"
        verbose_name_plural = "KPI Threshold Configs"
        ordering = ['company', 'metric_code']
        unique_together = [['company', 'metric_code', 'applies_to']]
        indexes = [
            models.Index(fields=['company', 'metric_code']),
        ]

    def __str__(self):
        return f"Threshold {self.metric_code} ({self.direction}) {self.green_max}/{self.amber_max}"


DASHBOARD_AUDIENCE_CHOICES = (
    ('executive', 'Executive'),
    ('pmo', 'PMO'),
    ('pm', 'Project Manager'),
    ('resource', 'Resource Manager'),
    ('finance', 'Finance'),
    ('risk', 'Risk'),
    ('quality', 'Quality'),
)

WIDGET_VIZ_CHOICES = (
    ('kpi_card', 'KPI Card'),
    ('line', 'Line'),
    ('bar', 'Bar'),
    ('gauge', 'Gauge'),
    ('heatmap', 'Heatmap'),
    ('table', 'Table'),
    ('gantt', 'Gantt'),
    ('sankey', 'Sankey'),
    ('donut', 'Donut'),
)


class DashboardDefinition(models.Model):
    """A configurable dashboard layout for an audience (executive/pmo/pm/...)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='dashboard_definitions')
    name = models.CharField(max_length=200)
    audience = models.CharField(choices=DASHBOARD_AUDIENCE_CHOICES, max_length=15, default='pmo')
    is_system = models.BooleanField(default=False, help_text="System dashboards are protected from delete")
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='owned_dashboards')
    layout = models.JSONField(default=dict, blank=True, help_text="Grid/layout config")

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_dashboards')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Dashboard Definition"
        verbose_name_plural = "Dashboard Definitions"
        ordering = ['company', 'name']
        unique_together = [['company', 'name']]
        indexes = [models.Index(fields=['company', 'audience'])]

    def __str__(self):
        return f"Dashboard {self.name} [{self.audience}]"


class DashboardWidget(models.Model):
    """One widget on a DashboardDefinition; ``widget_code`` maps to a query service."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dashboard = models.ForeignKey(
        DashboardDefinition, on_delete=models.CASCADE, related_name='widgets')
    widget_code = models.CharField(max_length=50, help_text="Maps to a dashboard widget query service")
    title = models.CharField(max_length=200)
    viz_type = models.CharField(choices=WIDGET_VIZ_CHOICES, max_length=15, default='kpi_card')
    config = models.JSONField(default=dict, blank=True, help_text="Filters/scope for this widget")
    position = models.JSONField(default=dict, blank=True, help_text="Grid position {x,y,w,h}")
    required_permission = models.CharField(max_length=100, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Dashboard Widget"
        verbose_name_plural = "Dashboard Widgets"
        ordering = ['dashboard', 'created_at']
        indexes = [models.Index(fields=['dashboard'])]

    def __str__(self):
        return f"{self.title} [{self.widget_code}/{self.viz_type}]"
