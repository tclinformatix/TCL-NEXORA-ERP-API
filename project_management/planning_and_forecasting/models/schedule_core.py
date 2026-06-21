import uuid
from django.db import models
from django.core.exceptions import ValidationError
from django.utils.timezone import now
from snapshot.models import EmployeeModelSnapshot
from project_management.models import Project, ProjectWorks


'''
Documentation:

ProjectSchedule — A "plan document" / planning-baseline container. A project can have
multiple schedule versions (original baseline, revised, current). This is the root object
a Gantt chart loads and the anchor for variance (planned vs actual).

ScheduleTask — Each row/bar on the Gantt. Core unit of planning. Holds planned vs actual
dates and progress; parent_task builds the WBS hierarchy; project_work bridges to the
existing operational WBS for traceability.

TaskDependency — Predecessor/successor links (FS/SS/FF/SF + lag) — the arrows on the Gantt
and the basis for critical-path analysis (Phase 4).

ResourceAssignment — The "who" layer (RACI + allocation %). Generalised in Phase 2.

Milestone — Named checkpoint with business significance (contractual/payment/regulatory),
sign-off and penalty metadata beyond the Gantt diamond.

TaskProgressLog — Time-series progress feeding S-curve / velocity analysis.

ForecastSnapshot — Periodic EVM health photo (PV/EV/AC, SPI/CPI, EAC/ETC) consumed by
Phases 4/8/9/10.
'''


class ProjectSchedule(models.Model):
    """
    Top-level planning container for a project (a Planning Baseline container).
    Each project can have multiple schedule versions (original, revised, current).
    """

    SCHEDULE_STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('baseline', 'Baseline'),        # locked as the original plan
        ('active', 'Active'),            # currently being tracked against
        ('revised', 'Revised'),          # updated mid-project
        ('archived', 'Archived'),
    )

    BASELINE_TYPE_CHOICES = (
        ('original', 'Original'),
        ('revised', 'Revised'),
        ('current', 'Current'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='schedules')
    title = models.CharField(max_length=200, null=False, blank=False)
    description = models.TextField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    status = models.CharField(choices=SCHEDULE_STATUS_CHOICES, max_length=15, default='draft')

    planning_start_date = models.DateField()
    planning_end_date = models.DateField()

    # ---- Planning-baseline container fields (Phase 1) ----
    program = models.ForeignKey(
        'planning_and_forecasting.Program', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='schedules'
    )
    calendar = models.ForeignKey(
        'planning_and_forecasting.Calendar', null=True, blank=True,
        on_delete=models.PROTECT, related_name='schedules',
        help_text="Default calendar for tasks in this schedule"
    )
    baseline_type = models.CharField(
        choices=BASELINE_TYPE_CHOICES, max_length=10, default='current',
        help_text="Drives variance comparison"
    )
    is_locked = models.BooleanField(default=False, help_text="True when frozen as a baseline")
    parent_revision = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='revisions'
    )
    frozen_at = models.DateTimeField(null=True, blank=True)
    frozen_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='frozen_schedules'
    )
    baseline_at = models.DateTimeField(null=True, blank=True)
    baseline_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='baselined_schedules'
    )

    created_by = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='created_schedules')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Schedule"
        verbose_name_plural = "Project Schedules"
        ordering = ['-created_at']
        unique_together = [['project', 'version']]
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['program']),
        ]

    def __str__(self):
        return f"Schedule: {self.title} | {self.project.project_name} v{self.version} ({self.status})"


class ScheduleTask(models.Model):
    """
    Individual task/activity within a schedule — each bar on the Gantt chart.
    Supports an unlimited WBS hierarchy via parent_task and optional bridge to
    the existing ProjectWorks for traceability.
    """

    TASK_STATUS_CHOICES = (
        ('not_started', 'Not Started'),
        ('in_progress', 'In Progress'),
        ('on_hold', 'On Hold'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    )

    PRIORITY_CHOICES = (
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    )

    TASK_TYPE_CHOICES = (
        ('summary', 'Summary'),
        ('work_package', 'Work Package'),
        ('activity', 'Activity'),
        ('milestone', 'Milestone'),
    )

    # Primavera-style scheduling constraints (enforced by the Phase 4 scheduler;
    # validated/stored here).
    CONSTRAINT_TYPE_CHOICES = (
        ('asap', 'As Soon As Possible'),
        ('alap', 'As Late As Possible'),
        ('snet', 'Start No Earlier Than'),
        ('snlt', 'Start No Later Than'),
        ('fnet', 'Finish No Earlier Than'),
        ('fnlt', 'Finish No Later Than'),
        ('mso', 'Must Start On'),
        ('mfo', 'Must Finish On'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.PROTECT, related_name='tasks')

    # Optional: link to existing ProjectWorks for WBS traceability
    project_work = models.ForeignKey(ProjectWorks, null=True, blank=True, on_delete=models.SET_NULL, related_name='schedule_tasks')

    # Task hierarchy
    parent_task = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='subtasks')

    # Display order in the Gantt Chart
    sort_order = models.PositiveIntegerField(default=0)
    wbs_code = models.CharField(max_length=50, null=True, blank=True)

    task_name = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)

    # ---- Scheduling ----
    planned_start = models.DateField()
    planned_end = models.DateField()
    actual_start = models.DateField(null=True, blank=True)
    actual_end = models.DateField(null=True, blank=True)

    planned_duration_days = models.PositiveIntegerField(null=True, blank=True)

    # ---- Progress ----
    progress_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0.00, help_text="0.00 to 100.00")
    status = models.CharField(choices=TASK_STATUS_CHOICES, max_length=15, default='not_started')

    # ---- WBS classification & scheduling ----
    task_type = models.CharField(choices=TASK_TYPE_CHOICES, max_length=15, default='activity')
    calendar = models.ForeignKey(
        'planning_and_forecasting.Calendar', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='tasks',
        help_text="Overrides the schedule's calendar for this task"
    )
    constraint_type = models.CharField(choices=CONSTRAINT_TYPE_CHOICES, max_length=10, default='asap')
    constraint_date = models.DateField(null=True, blank=True)

    # ---- Baseline snapshot (inline, for the current baseline) ----
    baseline_start = models.DateField(null=True, blank=True)
    baseline_end = models.DateField(null=True, blank=True)
    baseline_duration_days = models.PositiveIntegerField(null=True, blank=True)

    # ---- EVM / roll-up ----
    weight = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True,
                                 help_text="Roll-up / EVM weight (defaults by duration)")
    budget_at_completion = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True,
                                               help_text="PV anchor (set by Phase 3)")

    # ---- CPM fields (computed by Phase 4; stored for reuse) ----
    early_start = models.DateField(null=True, blank=True)
    early_finish = models.DateField(null=True, blank=True)
    late_start = models.DateField(null=True, blank=True)
    late_finish = models.DateField(null=True, blank=True)
    total_float_days = models.IntegerField(null=True, blank=True)
    free_float_days = models.IntegerField(null=True, blank=True)

    responsible = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='responsible_tasks'
    )

    # ---- Flags ----
    is_milestone = models.BooleanField(default=False, help_text="Milestones have zero duration and appear as diamonds on the Gantt")
    is_critical_path = models.BooleanField(default=False, help_text="Flagged if task is on the critical path")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Schedule Task"
        verbose_name_plural = "Schedule Tasks"
        ordering = ['sort_order', 'planned_start']
        indexes = [
            models.Index(fields=['schedule', 'sort_order']),
            models.Index(fields=['schedule', 'task_type']),
            models.Index(fields=['status']),
            models.Index(fields=['planned_start', 'planned_end']),
            models.Index(fields=['is_milestone']),
            models.Index(fields=['is_critical_path']),
        ]

    @property
    def is_overdue(self):
        if self.status == 'completed' or not self.planned_end:
            return False
        return now().date() > self.planned_end and self.progress_percentage < 100

    @property
    def delay_days(self):
        """Days behind schedule (positive = late, negative = ahead)."""
        if self.actual_end and self.planned_end:
            return (self.actual_end - self.planned_end).days
        if self.planned_end and self.status != 'completed':
            today = now().date()
            if today > self.planned_end:
                return (today - self.planned_end).days
        return 0

    def __str__(self):
        return f"{'Milestone Enabled: True ' if self.is_milestone else 'MileStone Enabled: False '}{self.task_name} | {self.planned_start} → {self.planned_end} | {self.progress_percentage}%"


class TaskDependency(models.Model):
    """
    Predecessor/successor relationships between tasks (the Gantt arrows).
    FS / SS / FF / SF with optional lag (positive = delay, negative = lead).
    """

    DEPENDENCY_TYPE_CHOICES = (
        ('FS', 'Finish to Start'),
        ('SS', 'Start to Start'),
        ('FF', 'Finish to Finish'),
        ('SF', 'Start to Finish'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    predecessor = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='successor_dependencies')
    successor = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='predecessor_dependencies')

    dependency_type = models.CharField(choices=DEPENDENCY_TYPE_CHOICES, max_length=2, default='FS')

    lag_days = models.IntegerField(default=0, help_text="Lag in working days. Positive = delay, negative = lead/overlap.")

    class Meta:
        verbose_name = "Task Dependency"
        verbose_name_plural = "Task Dependencies"
        unique_together = [['predecessor', 'successor']]
        indexes = [
            models.Index(fields=['predecessor']),
            models.Index(fields=['successor']),
        ]

    def clean(self):
        if self.predecessor == self.successor:
            raise ValidationError("A task cannot depend on itself.")
        if self.predecessor.schedule != self.successor.schedule:
            raise ValidationError("Both tasks must belong to the same schedule.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.predecessor.task_name} --[{self.dependency_type} +{self.lag_days}d]--> {self.successor.task_name}"


class ResourceAssignment(models.Model):
    """
    Assigns a Resource (any type) — or, for back-compat, an employee — to a task
    with allocation, RACI role, booking state and resolved cost. Generalised in
    Phase 2: ``resource`` is the canonical target; ``employee`` is kept and is
    populated when the resource is personnel.
    """

    ASSIGNMENT_ROLE_CHOICES = (
        ('responsible', 'Responsible'),
        ('accountable', 'Accountable'),
        ('consulted', 'Consulted'),
        ('informed', 'Informed'),
        ('supervisor', 'Supervisor'),
    )

    BOOKING_TYPE_CHOICES = (
        ('soft', 'Soft (tentative)'),
        ('hard', 'Hard (committed)'),
    )

    STATUS_CHOICES = (
        ('proposed', 'Proposed'),
        ('confirmed', 'Confirmed'),
        ('released', 'Released'),
        ('completed', 'Completed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    task = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='assignments')
    resource = models.ForeignKey(
        'planning_and_forecasting.Resource', null=True, blank=True,
        on_delete=models.PROTECT, related_name='assignments',
    )
    employee = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT, related_name='task_assignments',
    )

    role = models.CharField(choices=ASSIGNMENT_ROLE_CHOICES, max_length=15, default='responsible')

    allocation_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, default=100.00,
        help_text="Percentage of the resource's time allocated (e.g., 50.00 = half time)"
    )

    assigned_from = models.DateField(null=True, blank=True)
    assigned_to = models.DateField(null=True, blank=True)

    planned_hours = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    actual_hours = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=0)
    planned_units = models.DecimalField(
        max_digits=18, decimal_places=3, null=True, blank=True,
        help_text="Quantity for material/equipment (vs hours for labour)",
    )

    rate_snapshot = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                        help_text="Resolved ResourceRate at assignment time")
    currency = models.CharField(max_length=3, default='BDT')
    planned_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    actual_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    booking_type = models.CharField(choices=BOOKING_TYPE_CHOICES, max_length=10, default='soft')
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='proposed')

    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource Assignment"
        verbose_name_plural = "Resource Assignments"
        unique_together = [['task', 'employee', 'role']]
        indexes = [
            models.Index(fields=['employee']),
            models.Index(fields=['task']),
            models.Index(fields=['resource']),
            models.Index(fields=['booking_type', 'status']),
        ]

    def clean(self):
        super().clean()
        if not self.resource_id and not self.employee_id:
            raise ValidationError("An assignment must target a resource (or, for back-compat, an employee).")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        target = self.resource.name if self.resource_id else (
            self.employee.employee_full_name if self.employee_id else 'unassigned')
        return f"{target} → {self.task.task_name} ({self.role}, {self.allocation_percentage}%)"


class Milestone(models.Model):
    """
    Named project milestones with contractual/delivery significance.
    Links to a ScheduleTask (is_milestone=True) and carries sign-off metadata.
    """

    MILESTONE_TYPE_CHOICES = (
        ('contractual', 'Contractual'),
        ('internal', 'Internal'),
        ('regulatory', 'Regulatory'),
        ('payment', 'Payment'),
        ('delivery', 'Delivery'),
    )

    MILESTONE_STATUS_CHOICES = (
        ('upcoming', 'Upcoming'),
        ('at_risk', 'At Risk'),
        ('achieved', 'Achieved'),
        ('missed', 'Missed'),
        ('deferred', 'Deferred'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='milestones')
    task = models.OneToOneField(
        ScheduleTask, on_delete=models.CASCADE, related_name='milestone_detail',
        null=True, blank=True, help_text="Linked schedule task (should have is_milestone=True)"
    )

    name = models.CharField(max_length=200)
    milestone_type = models.CharField(choices=MILESTONE_TYPE_CHOICES, max_length=15, default='internal')
    status = models.CharField(choices=MILESTONE_STATUS_CHOICES, max_length=15, default='upcoming')

    target_date = models.DateField()
    actual_date = models.DateField(null=True, blank=True)

    is_contractual = models.BooleanField(default=False)
    requires_sign_off = models.BooleanField(default=False)
    penalty_clause = models.TextField(null=True, blank=True, help_text="Penalty details if milestone is missed")

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='approved_milestones'
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Milestone"
        verbose_name_plural = "Milestones"
        ordering = ['target_date']
        indexes = [
            models.Index(fields=['schedule', 'target_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"🔷 {self.name} | Target: {self.target_date} | {self.status}"


class TaskProgressLog(models.Model):
    """Time-series progress updates for a task (powers S-curve / velocity)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='progress_logs')

    log_date = models.DateField()
    progress_percentage = models.DecimalField(max_digits=5, decimal_places=2, help_text="Cumulative progress as of this date")
    remarks = models.TextField(null=True, blank=True)

    logged_by = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='progress_logs')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Task Progress Log"
        verbose_name_plural = "Task Progress Logs"
        ordering = ['-log_date']
        unique_together = [['task', 'log_date']]
        indexes = [
            models.Index(fields=['task', 'log_date']),
        ]

    def clean(self):
        if self.progress_percentage < 0 or self.progress_percentage > 100:
            raise ValidationError({'progress_percentage': 'Progress must be between 0 and 100.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.task.task_name} | {self.log_date} | {self.progress_percentage}%"


class ForecastSnapshot(models.Model):
    """Periodic EVM snapshot (PV/EV/AC, SPI/CPI, EAC/ETC) for a schedule."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='forecasts')

    snapshot_date = models.DateField()
    description = models.TextField(null=True, blank=True)

    planned_value = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="Budgeted cost of work scheduled (BCWS)")
    earned_value = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="Budgeted cost of work performed (BCWP)")
    actual_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="Actual cost of work performed (ACWP)")

    schedule_performance_index = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True, help_text="SPI = EV / PV")
    cost_performance_index = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True, help_text="CPI = EV / AC")

    estimate_at_completion = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="EAC = BAC / CPI")
    estimate_to_complete = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="ETC = EAC - AC")

    # ---- EVM extension (Phase 4 Part 2) ----
    schedule_variance_days = models.IntegerField(null=True, blank=True,
                                                 help_text="Earned-schedule SV in working days (+ve = ahead)")
    cost_variance = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="CV = EV - AC")
    vac = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True, help_text="VAC = BAC - EAC")
    tcpi = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True,
                               help_text="To-Complete Performance Index = (BAC-EV)/(BAC-AC)")
    velocity = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
                                   help_text="Progress/earned-value rate (set by Part 3)")

    FORECAST_METHOD_CHOICES = (
        ('cpi', 'CPI-based'),
        ('spi', 'SPI-based'),
        ('composite', 'Composite'),
        ('manual', 'Manual'),
    )
    method = models.CharField(choices=FORECAST_METHOD_CHOICES, max_length=10, default='cpi')
    confidence = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                     help_text="0..1 confidence in the forecast (lower when budget absent)")

    overall_progress_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    forecasted_end_date = models.DateField(null=True, blank=True, help_text="Projected completion date based on current velocity")

    created_by = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='forecasts_created')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Forecast Snapshot"
        verbose_name_plural = "Forecast Snapshots"
        ordering = ['-snapshot_date']
        unique_together = [['schedule', 'snapshot_date']]
        indexes = [
            models.Index(fields=['schedule', 'snapshot_date']),
        ]

    def __str__(self):
        return f"Forecast | {self.schedule.project.project_name} | {self.snapshot_date} | SPI: {self.schedule_performance_index}"


class TaskBaselineSnapshot(models.Model):
    """
    Immutable per-baseline capture of a task's planned figures, written when a
    schedule is frozen as a baseline. Read for historical variance without
    mutating the live tasks.
    """

    BASELINE_TYPE_CHOICES = (
        ('original', 'Original'),
        ('revised', 'Revised'),
        ('current', 'Current'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='baseline_snapshots')
    task = models.ForeignKey(ScheduleTask, on_delete=models.CASCADE, related_name='baseline_snapshots')
    baseline_type = models.CharField(choices=BASELINE_TYPE_CHOICES, max_length=10, default='original')
    baseline_start = models.DateField(null=True, blank=True)
    baseline_end = models.DateField(null=True, blank=True)
    baseline_duration_days = models.PositiveIntegerField(null=True, blank=True)
    baseline_progress = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    baseline_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    captured_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Task Baseline Snapshot"
        verbose_name_plural = "Task Baseline Snapshots"
        ordering = ['schedule', '-captured_at']
        indexes = [
            models.Index(fields=['schedule', 'task']),
        ]

    def __str__(self):
        return f"Baseline[{self.baseline_type}] {self.task.task_name} | {self.baseline_start} → {self.baseline_end}"


class PlanVariance(models.Model):
    """
    Materialised plan-vs-baseline variance fact, refreshed by the service.
    A null `task` denotes a schedule-level (rolled-up) variance row.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule, on_delete=models.CASCADE, related_name='plan_variances')
    task = models.ForeignKey(ScheduleTask, null=True, blank=True, on_delete=models.CASCADE, related_name='plan_variances')
    as_of_date = models.DateField()
    start_variance_days = models.IntegerField(default=0)
    finish_variance_days = models.IntegerField(default=0)
    duration_variance_days = models.IntegerField(default=0)
    progress_variance = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    cost_variance = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Plan Variance"
        verbose_name_plural = "Plan Variances"
        ordering = ['schedule', '-as_of_date']
        indexes = [
            models.Index(fields=['schedule', 'as_of_date']),
        ]

    def __str__(self):
        scope = self.task.task_name if self.task else 'SCHEDULE'
        return f"Variance {scope} @ {self.as_of_date} | finish {self.finish_variance_days}d"
