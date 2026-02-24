import uuid
from django.db import models
from django.core.exceptions import ValidationError
from django.utils.timezone import now
from snapshot.models import EmployeeModelSnapshot
from project_management.models import Project, ProjectWorks


'''
Documentation:

ProjectSchedule — Think of this as a "plan document." A single project can have multiple schedules: v1 is your baseline (the original plan you committed to), v2 is the revised plan after scope changes. This is the root object your Gantt chart loads. Without this, you have no container to hold tasks, and no way to compare "what we planned" vs "what actually happened."

ScheduleTask — Each row/bar on your Gantt chart. This is the core unit of planning. It holds when something should happen (planned_start/end), when it actually happened (actual_start/end), and how far along it is (progress_percentage). The parent_task field creates the hierarchy (summary tasks that group subtasks), and project_work optionally links back to your existing WBS structure so you don't lose traceability. The is_milestone flag turns a task into a zero-duration diamond marker.

TaskDependency — The arrows connecting bars on the Gantt. This answers "what must finish before this can start?" The standard types (FS, SS, FF, SF) plus lag_days let you model real scheduling constraints like "painting can't start until plastering finishes + 2 days drying time." Without dependencies, your Gantt is just a list of dates with no logical chain, and you can't calculate the critical path.

ResourceAssignment — The "who" layer. This assigns employees to tasks with a role (using RACI: Responsible, Accountable, Consulted, Informed) and an allocation_percentage (e.g., John is 50% on Task A and 50% on Task B). This is what powers the workload view — if someone's total allocation exceeds 100%, they're overbooked and you need to rebalance.

Milestone — A named checkpoint with business significance beyond just being a task flag. While ScheduleTask.is_milestone=True handles the Gantt rendering, this model adds metadata like whether it's contractual (with penalty clauses), requires sign-off, or triggers a payment. Construction projects typically have contractual milestones that carry real financial penalties if missed.

TaskProgressLog — A time-series record of progress. Instead of just knowing "Task X is at 60% right now," you know it was 20% on Jan 5, 40% on Jan 12, 60% on Jan 19. This historical data powers S-curve charts and lets you see if a task is accelerating or stalling. When you log progress, it auto-updates the parent task's status (not_started → in_progress → completed).

ForecastSnapshot — A periodic "health check photo" of the entire schedule using Earned Value Management (EVM). It captures: are we ahead or behind schedule (SPI), are we over or under budget (CPI), and at this rate, when will we actually finish and how much will it cost (EAC). Taking these snapshots weekly/monthly lets you see trends — is the project getting healthier or sicker over time?

'''

class ProjectSchedule(models.Model):

    """
    Top-level planning container for a project.
    Each project can have multiple schedule versions (baseline, revised, etc.).
    This is the root object that a Gantt chart renders.
    """

    SCHEDULE_STATUS_CHOICES = (
        ('draft','Draft'),
        ('baseline','Baseline'),        # locked as the original plan
        ('active','Active'),            # currently being tracked against
        ('revised','Revised'),          # updated mid-project
        ('archived','Archived'),
    )

    id = models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    project = models.ForeignKey(Project,on_delete=models.PROTECT,related_name='schedules')
    title = models.CharField(max_length=200,null=False,blank=False)
    description = models.TextField(null=True,blank=True)
    version = models.PositiveIntegerField(default=1)

    status = models.CharField(choices=SCHEDULE_STATUS_CHOICES,max_length=15,default='draft')

    planning_start_date = models.DateField()
    planning_end_date = models.DateField()

    created_by = models.ForeignKey(EmployeeModelSnapshot,on_delete=models.PROTECT,related_name='created_schedules')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Schedule"
        verbose_name_plural = "Project Schedules"
        ordering = ['-created_at']
        unique_together = [['project','version']]
        indexes = [
            models.Index(fields=['project','status'])
        ]
    
    # Apply clean in serializers
    # def clean(self):
    #     if self.planned_end_date and self.planned_start_date:
    #         if self.planned_end_date < self.planned_start_date:
    #             raise ValidationError({
    #                 'planned_end_date': 'End date cannot be before start date.'
    #             })

    def __str__(self):
        return f"Schedule: {self.title} | {self.project.project_name} v{self.version} ({self.status})"
    
class ScheduleTask(models.Model):

    """
    Individual task/activity within a schedule — each bar on the Gantt chart.
    Tasks can optionally link to a ProjectWork for traceability to the WBS.
    Supports hierarchy (summary tasks → subtasks) via parent_task.

    """ 

    TASK_STATUS_CHOICES = (
        ('not_started','Not Started'),
        ('in_progress','In Progress'),
        ('on_hold','On Hold'),
        ('completed','Completed'),
        ('cancelled','Cancelled'),
    )

    PRIORITY_CHOICES = (
        ('low','Low'),
        ('medium','Medium'),
        ('high','High'),
        ('critical','Critical'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(ProjectSchedule,on_delete=models.PROTECT,related_name='tasks')
    
    # Optional: link to existing ProjectWorks for WBS traceability
    project_work = models.ForeignKey(ProjectWorks,null=True,blank=True,on_delete=models.SET_NULL,related_name='schedule_tasks')

    # Task hierarchy
    parent_task = models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT,related_name='subtasks')

    # Display order in the Gantt Chart
    sort_order = models.PositiveIntegerField(default=0)
    wbs_code = models.CharField(max_length=50,null=True,blank=True)

    task_name = models.CharField(max_length=200)
    description = models.TextField(null=True,blank=True)

    # ---- Scheduling ----
    planned_start = models.DateField()
    planned_end = models.DateField()
    actual_start = models.DateField(null=True,blank=True)
    actual_end = models.DateField(null=True,blank=True)

    # Duration in working days (can be auto-calculated or manually set)
    planned_duration_days = models.PositiveIntegerField(null=True,blank=True)

    # ---- Progress ----
    progress_percentage = models.DecimalField(max_digits=5,decimal_places=2,default=0.00,help_text="0.00 to 100.00")
    status = models.CharField(choices=TASK_STATUS_CHOICES,max_length=15,default='not_started')

    # ---- Flags ----
    is_milestone = models.BooleanField(default=False,help_text="Milestones have zero duration and appear as diamonds on the Gantt")
    is_critical_path = models.BooleanField(default=False,help_text="Flagged if task is on the critical path")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Schedule Task"
        verbose_name_plural = "Schedule Tasks"
        ordering = ['sort_order', 'planned_start']
        indexes = [
            models.Index(fields=['schedule', 'sort_order']),
            models.Index(fields=['status']),
            models.Index(fields=['planned_start', 'planned_end']),
            models.Index(fields=['is_milestone']),
            models.Index(fields=['is_critical_path']),
        ]

    # Add this validations in serializers
    # def clean(self):
    #     if self.planned_end and self.planned_start:
    #         if not self.is_milestone and self.planned_end < self.planned_start:
    #             raise ValidationError({
    #                 'planned_end': 'End date cannot be before start date.'
    #             })

    #     if self.actual_end and self.actual_start:
    #         if self.actual_end < self.actual_start:
    #             raise ValidationError({
    #                 'actual_end': 'Actual end date cannot be before actual start date.'
    #             })

    #     if self.progress_percentage < 0 or self.progress_percentage > 100:
    #         raise ValidationError({
    #             'progress_percentage': 'Progress must be between 0 and 100.'
    #         })

    #     if self.parent_task:
    #         if self.parent_task == self:
    #             raise ValidationError({'parent_task': 'A task cannot be its own parent.'})
    #         if self.parent_task.schedule != self.schedule:
    #             raise ValidationError({
    #                 'parent_task': 'Parent task must belong to the same schedule.'
    #             })

    #     if self.is_milestone:
    #         self.planned_end = self.planned_start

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
    Defines predecessor/successor relationships between tasks.
    These render as arrows between bars on the Gantt chart.
    
    Dependency types follow standard project management:
    - FS: Finish-to-Start (most common — B can't start until A finishes)
    - SS: Start-to-Start  (B can't start until A starts)
    - FF: Finish-to-Finish (B can't finish until A finishes)
    - SF: Start-to-Finish  (B can't finish until A starts)
    """

    DEPENDENCY_TYPE_CHOICES = (
        ('FS', 'Finish to Start'),
        ('SS', 'Start to Start'),
        ('FF', 'Finish to Finish'),
        ('SF', 'Start to Finish'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    predecessor = models.ForeignKey(ScheduleTask,on_delete=models.CASCADE,related_name='successor_dependencies')
    successor = models.ForeignKey(ScheduleTask,on_delete=models.CASCADE,related_name='predecessor_dependencies')

    dependency_type = models.CharField(choices=DEPENDENCY_TYPE_CHOICES,max_length=2,default='FS' )

    # Lag: positive = delay after dependency, negative = overlap (lead time)
    lag_days = models.IntegerField(default=0,help_text="Lag in working days. Positive = delay, negative = lead/overlap.")

    class Meta:
        verbose_name = "Task Dependency"
        verbose_name_plural = "Task Dependencies"
        unique_together = [['predecessor', 'successor']]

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
    Assigns employees to tasks with allocation percentage and role.
    Enables resource leveling, workload visualization, and availability planning.
    """

    ASSIGNMENT_ROLE_CHOICES = (
        ('responsible', 'Responsible'),       # does the work
        ('accountable', 'Accountable'),       # owns the outcome
        ('consulted', 'Consulted'),           # provides input
        ('informed', 'Informed'),             # kept in the loop
        ('supervisor', 'Supervisor'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    task = models.ForeignKey(
        ScheduleTask,
        on_delete=models.CASCADE,
        related_name='assignments'
    )
    employee = models.ForeignKey(
        EmployeeModelSnapshot,
        on_delete=models.PROTECT,
        related_name='task_assignments'
    )

    role = models.CharField(
        choices=ASSIGNMENT_ROLE_CHOICES,
        max_length=15,
        default='responsible'
    )

    # What percentage of the person's time is allocated to this task
    allocation_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=100.00,
        help_text="Percentage of employee's time allocated (e.g., 50.00 = half time)"
    )

    # Optional date range override (subset of task dates)
    assigned_from = models.DateField(null=True, blank=True)
    assigned_to = models.DateField(null=True, blank=True)

    # Planned vs actual hours for cost tracking
    planned_hours = models.DecimalField(
        max_digits=10, decimal_places=2,
        null=True, blank=True
    )
    actual_hours = models.DecimalField(
        max_digits=10, decimal_places=2,
        null=True, blank=True,
        default=0
    )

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
        ]

    def clean(self):
        if self.allocation_percentage <= 0 or self.allocation_percentage > 100:
            raise ValidationError({
                'allocation_percentage': 'Allocation must be between 0 and 100.'
            })
        if self.assigned_from and self.assigned_to:
            if self.assigned_to < self.assigned_from:
                raise ValidationError({
                    'assigned_to': 'Assignment end date cannot be before start date.'
                })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee.employee_full_name} → {self.task.task_name} ({self.role}, {self.allocation_percentage}%)"


class Milestone(models.Model):
    """
    Named project milestones with contractual/delivery significance.
    Links to a ScheduleTask (with is_milestone=True) for Gantt rendering,
    but carries extra metadata like contractual deadlines and sign-off.
    """

    MILESTONE_TYPE_CHOICES = (
        ('contractual', 'Contractual'),      # client-facing deadline
        ('internal', 'Internal'),            # internal checkpoint
        ('regulatory', 'Regulatory'),        # compliance/permits
        ('payment', 'Payment'),              # payment trigger
        ('delivery', 'Delivery'),            # handover/delivery
    )

    MILESTONE_STATUS_CHOICES = (
        ('upcoming', 'Upcoming'),
        ('at_risk', 'At Risk'),
        ('achieved', 'Achieved'),
        ('missed', 'Missed'),
        ('deferred', 'Deferred'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(
        ProjectSchedule,
        on_delete=models.CASCADE,
        related_name='milestones'
    )
    task = models.OneToOneField(
        ScheduleTask,
        on_delete=models.CASCADE,
        related_name='milestone_detail',
        null=True,
        blank=True,
        help_text="Linked schedule task (should have is_milestone=True)"
    )

    name = models.CharField(max_length=200)
    milestone_type = models.CharField(
        choices=MILESTONE_TYPE_CHOICES,
        max_length=15,
        default='internal'
    )
    status = models.CharField(
        choices=MILESTONE_STATUS_CHOICES,
        max_length=15,
        default='upcoming'
    )

    target_date = models.DateField()
    actual_date = models.DateField(null=True, blank=True)

    # Contractual penalty/importance flag
    is_contractual = models.BooleanField(default=False)
    penalty_clause = models.TextField(
        null=True,
        blank=True,
        help_text="Penalty details if milestone is missed"
    )

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='approved_milestones'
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
    """
    Tracks progress updates over time for each task.
    Enables S-curve / earned value analysis and historical tracking.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task = models.ForeignKey(
        ScheduleTask,
        on_delete=models.CASCADE,
        related_name='progress_logs'
    )

    log_date = models.DateField()
    progress_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        help_text="Cumulative progress as of this date"
    )
    remarks = models.TextField(null=True, blank=True)

    logged_by = models.ForeignKey(
        EmployeeModelSnapshot,
        on_delete=models.PROTECT,
        related_name='progress_logs'
    )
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
            raise ValidationError({
                'progress_percentage': 'Progress must be between 0 and 100.'
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.task.task_name} | {self.log_date} | {self.progress_percentage}%"


class ForecastSnapshot(models.Model):
    """
    Periodic forecast capturing planned vs actual at a point in time.
    Supports earned value management (EVM) metrics:
    - PV (Planned Value), EV (Earned Value), AC (Actual Cost)
    - SPI (Schedule Performance Index), CPI (Cost Performance Index)
    - EAC (Estimate at Completion), ETC (Estimate to Complete)
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule = models.ForeignKey(
        ProjectSchedule,
        on_delete=models.CASCADE,
        related_name='forecasts'
    )

    snapshot_date = models.DateField()
    description = models.TextField(null=True, blank=True)

    # ---- Earned Value Management (EVM) Fields ----
    planned_value = models.DecimalField(
        max_digits=20, decimal_places=4, null=True, blank=True,
        help_text="Budgeted cost of work scheduled (BCWS)"
    )
    earned_value = models.DecimalField(
        max_digits=20, decimal_places=4, null=True, blank=True,
        help_text="Budgeted cost of work performed (BCWP)"
    )
    actual_cost = models.DecimalField(
        max_digits=20, decimal_places=4, null=True, blank=True,
        help_text="Actual cost of work performed (ACWP)"
    )

    # ---- Derived Indices (can be auto-calculated in serializer/service) ----
    schedule_performance_index = models.DecimalField(
        max_digits=6, decimal_places=4, null=True, blank=True,
        help_text="SPI = EV / PV  (>1 = ahead, <1 = behind)"
    )
    cost_performance_index = models.DecimalField(
        max_digits=6, decimal_places=4, null=True, blank=True,
        help_text="CPI = EV / AC  (>1 = under budget, <1 = over budget)"
    )

    estimate_at_completion = models.DecimalField(
        max_digits=20, decimal_places=4, null=True, blank=True,
        help_text="EAC = BAC / CPI"
    )
    estimate_to_complete = models.DecimalField(
        max_digits=20, decimal_places=4, null=True, blank=True,
        help_text="ETC = EAC - AC"
    )

    # Overall schedule health
    overall_progress_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    forecasted_end_date = models.DateField(
        null=True, blank=True,
        help_text="Projected completion date based on current velocity"
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot,
        on_delete=models.PROTECT,
        related_name='forecasts_created'
    )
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