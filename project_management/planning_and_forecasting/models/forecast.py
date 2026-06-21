"""
Schedule Forecast Engine (Phase 4) — result-store models.

These tables persist the output of the pure compute engines
(``engine_core/scheduling`` CPM/PERT, ``engine_core/evm``, ``engine_core/forecasting``,
``engine_core/simulation``). Computation is stateless; the calling service/task
writes the results here. Re-runs are idempotent per ``(schedule, as_of_date)``.

Phase 4 also *fills in* fields already present on ``ScheduleTask``
(early/late/float, is_critical_path) and extends ``ForecastSnapshot`` — see
``schedule_core.py``.
"""

import uuid
from django.db import models

from snapshot.models import EmployeeModelSnapshot
from .schedule_core import ProjectSchedule, ScheduleTask, Milestone


class ScheduleAnalysis(models.Model):
    """
    Header for one CPM/PERT analysis run of a schedule. Idempotent per
    ``(schedule, as_of_date)`` — re-running replaces the previous run's results.
    """

    METHOD_CHOICES = (
        ('cpm', 'Critical Path Method'),
        ('pert', 'PERT (3-point)'),
    )

    STATUS_CHOICES = (
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('delayed', 'Delayed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='analyses')

    as_of_date = models.DateField()
    method = models.CharField(choices=METHOD_CHOICES, max_length=5, default='cpm')

    project_finish_date = models.DateField(null=True, blank=True)
    critical_path_length_days = models.IntegerField(null=True, blank=True,
                                                    help_text="Working-day length of the critical path")
    total_float_min = models.IntegerField(null=True, blank=True)
    total_float_max = models.IntegerField(null=True, blank=True)

    spi = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True,
                              help_text="Schedule Performance Index at run time (if EVM available)")
    overall_progress = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='on_track')

    computed_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='schedule_analyses')
    computed_at = models.DateTimeField(auto_now_add=True)
    duration_ms = models.IntegerField(null=True, blank=True, help_text="Engine wall-clock time")

    class Meta:
        verbose_name = "Schedule Analysis"
        verbose_name_plural = "Schedule Analyses"
        ordering = ['-as_of_date', '-computed_at']
        unique_together = [['schedule', 'as_of_date']]
        indexes = [
            models.Index(fields=['schedule', 'as_of_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"Analysis[{self.method}] {self.schedule_id} @ {self.as_of_date} | finish {self.project_finish_date}"


class TaskScheduleResult(models.Model):
    """
    Per-task CPM/PERT output for one analysis run. ES/EF/LS/LF + float are also
    written back onto ``ScheduleTask`` for fast Gantt reads; this row keeps the
    historical, per-run figures (incl. PERT expected/variance and prediction).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    analysis = models.ForeignKey(ScheduleAnalysis, on_delete=models.CASCADE, related_name='task_results')
    task = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='schedule_results')

    early_start = models.DateField(null=True, blank=True)
    early_finish = models.DateField(null=True, blank=True)
    late_start = models.DateField(null=True, blank=True)
    late_finish = models.DateField(null=True, blank=True)

    total_float_days = models.IntegerField(null=True, blank=True)
    free_float_days = models.IntegerField(null=True, blank=True)
    is_critical = models.BooleanField(default=False)

    pert_expected_duration = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    pert_variance = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)

    schedule_variance_days = models.IntegerField(null=True, blank=True,
                                                 help_text="CPM finish vs planned finish (working days; +ve = late)")
    predicted_finish = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Task Schedule Result"
        verbose_name_plural = "Task Schedule Results"
        ordering = ['analysis', 'early_start']
        unique_together = [['analysis', 'task']]
        indexes = [
            models.Index(fields=['analysis', 'is_critical']),
        ]

    def __str__(self):
        return f"{'★ ' if self.is_critical else ''}{self.task_id} | ES {self.early_start} EF {self.early_finish} | float {self.total_float_days}"


class TaskEstimate(models.Model):
    """
    Optional 3-point (PERT) duration estimate for a task, in working days.
    Drives PERT expected-duration (Phase 4 Part 1) and Monte-Carlo sampling
    (Part 5). When absent the engine derives a default spread from the task's
    planned duration.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task = models.OneToOneField(ScheduleTask, on_delete=models.CASCADE, related_name='estimate')

    optimistic_days = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    most_likely_days = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    pessimistic_days = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Task Estimate (3-point)"
        verbose_name_plural = "Task Estimates (3-point)"

    def __str__(self):
        return f"Estimate {self.task_id} | o={self.optimistic_days} m={self.most_likely_days} p={self.pessimistic_days}"


class BurnSeries(models.Model):
    """
    A burn-down / burn-up / S-curve point for a schedule (read model for charts).
    One row per ``(schedule, series_type, as_of_date)`` — regenerating replaces the
    set for that series.
    """

    SERIES_TYPE_CHOICES = (
        ('burn_down', 'Burn-down'),
        ('burn_up', 'Burn-up'),
        ('s_curve', 'S-curve'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='burn_series')
    series_type = models.CharField(choices=SERIES_TYPE_CHOICES, max_length=10)
    as_of_date = models.DateField()

    planned_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    actual_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    scope_total = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    remaining = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    velocity = models.DecimalField(max_digits=12, decimal_places=4, default=0,
                                   help_text="Units earned per working day since the previous point")

    class Meta:
        verbose_name = "Burn Series Point"
        verbose_name_plural = "Burn Series Points"
        ordering = ['schedule', 'series_type', 'as_of_date']
        unique_together = [['schedule', 'series_type', 'as_of_date']]
        indexes = [
            models.Index(fields=['schedule', 'series_type', 'as_of_date']),
        ]

    def __str__(self):
        return f"{self.series_type} {self.schedule_id} @ {self.as_of_date} | {self.actual_value}/{self.scope_total}"


class MilestonePrediction(models.Model):
    """Predicted vs target date for a milestone, derived from a CPM analysis run."""

    RISK_LEVEL_CHOICES = (
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    analysis = models.ForeignKey(ScheduleAnalysis, on_delete=models.CASCADE, related_name='milestone_predictions')
    milestone = models.ForeignKey(Milestone, on_delete=models.CASCADE, related_name='predictions')

    target_date = models.DateField()
    predicted_date = models.DateField(null=True, blank=True)
    slip_days = models.IntegerField(default=0, help_text="predicted − target in working days (+ve = late)")
    confidence = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    risk_level = models.CharField(choices=RISK_LEVEL_CHOICES, max_length=6, default='low')

    class Meta:
        verbose_name = "Milestone Prediction"
        verbose_name_plural = "Milestone Predictions"
        ordering = ['analysis', 'target_date']
        unique_together = [['analysis', 'milestone']]
        indexes = [
            models.Index(fields=['analysis', 'risk_level']),
        ]

    def __str__(self):
        return f"Predict {self.milestone_id} | target {self.target_date} → {self.predicted_date} ({self.slip_days}d)"


class DelayEvent(models.Model):
    """
    A recorded or projected delay affecting a schedule/task. Vendor/weather/risk
    delays feed schedule re-analysis; ``impact_on_critical`` flags whether the
    affected task sits on the critical path of the latest analysis.
    """

    DELAY_TYPE_CHOICES = (
        ('weather', 'Weather'),
        ('vendor', 'Vendor'),
        ('resource', 'Resource'),
        ('approval', 'Approval'),
        ('scope', 'Scope'),
        ('risk', 'Risk'),
        ('other', 'Other'),
    )

    STATUS_CHOICES = (
        ('projected', 'Projected'),
        ('active', 'Active'),
        ('resolved', 'Resolved'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='delay_events')
    task = models.ForeignKey(ScheduleTask, null=True, blank=True, on_delete=models.SET_NULL, related_name='delay_events')

    delay_type = models.CharField(choices=DELAY_TYPE_CHOICES, max_length=10, default='other')
    source_reference = models.CharField(max_length=120, null=True, blank=True,
                                        help_text="Vendor id / risk id / external feed reference")
    start_date = models.DateField()
    expected_days = models.IntegerField(default=0)
    actual_days = models.IntegerField(null=True, blank=True)
    impact_on_critical = models.BooleanField(default=False)
    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='projected')
    description = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='created_delay_events')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Delay Event"
        verbose_name_plural = "Delay Events"
        ordering = ['-start_date']
        indexes = [
            models.Index(fields=['schedule', 'status']),
            models.Index(fields=['delay_type']),
        ]

    def __str__(self):
        return f"Delay[{self.delay_type}] {self.schedule_id} +{self.expected_days}d ({self.status})"


class SimulationRun(models.Model):
    """
    Monte-Carlo schedule simulation result header. The engine samples per-task
    3-point durations N times, propagates each draw through the CPM network, and
    stores the finish-date distribution + per-task criticality index so the UI/
    reports render confidence bands without re-running. Executed as a Celery task.
    """

    METHOD_CHOICES = (
        ('pert_3point', 'PERT (beta) 3-point'),
        ('triangular', 'Triangular'),
        ('beta', 'Beta'),
    )

    STATUS_CHOICES = (
        ('queued', 'Queued'),
        ('running', 'Running'),
        ('done', 'Done'),
        ('failed', 'Failed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='simulations')

    iterations = models.IntegerField(default=1000)
    method = models.CharField(choices=METHOD_CHOICES, max_length=12, default='pert_3point')

    p10_finish = models.DateField(null=True, blank=True)
    p50_finish = models.DateField(null=True, blank=True)
    p80_finish = models.DateField(null=True, blank=True)
    p90_finish = models.DateField(null=True, blank=True)
    mean_finish = models.DateField(null=True, blank=True)
    std_dev_days = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    critical_index = models.JSONField(default=dict, blank=True,
                                      help_text="{task_id: % of iterations the task was critical}")

    status = models.CharField(choices=STATUS_CHOICES, max_length=8, default='queued')
    error_message = models.TextField(null=True, blank=True)

    run_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name='simulation_runs')
    run_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Simulation Run"
        verbose_name_plural = "Simulation Runs"
        ordering = ['-run_at']
        indexes = [
            models.Index(fields=['schedule', 'status']),
        ]

    def __str__(self):
        return f"Sim[{self.method}] {self.schedule_id} | {self.iterations}it | {self.status}"
