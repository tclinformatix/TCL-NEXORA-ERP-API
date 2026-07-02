import uuid
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.model_utils import ModelSettings
from .calendar import Calendar, CalendarShift


'''
Documentation — Phase 2 (Resource Planning Engine), Part 1: Resource core.

Resource — the unifying, polymorphic master every allocation points to. It is a
THIN POINTER to the system of record (employee snapshot, asset_management item,
inventory item, supplier) — descriptive truth (skills, pay, maintenance) is read
live or synced, never re-authored here.

Team / TeamMember — logical groupings of resources.

Skill / ResourceSkill — skill catalogue + the per-resource skill matrix. Personnel
skills may be synced from HRM; manual entry is allowed for non-HRM resources.

ResourceRate — time-bounded cost rates (hourly / daily / per-unit / fixed) used to
resolve and snapshot assignment cost (feeds Phase 3 budgeting).
'''


class Resource(models.Model):
    """Polymorphic resource master — a thin pointer to its system of record."""

    RESOURCE_TYPE_CHOICES = (
        ('personnel', 'Personnel'),
        ('team', 'Team'),
        ('machine', 'Machine'),
        ('vehicle', 'Vehicle'),
        ('asset', 'Asset'),
        ('tool', 'Tool'),
        ('material', 'Material'),
        ('consumable', 'Consumable'),
        ('contractor', 'Contractor'),
        ('vendor', 'Vendor'),
    )

    REFERENCE_SOURCE_CHOICES = (
        ('snapshot_employee', 'Employee Snapshot'),
        ('asset_mgmt', 'Asset Management'),
        ('inventory', 'Inventory'),
        ('supplier_mgmt', 'Supplier Management'),
        ('internal', 'Internal (no external source)'),
    )

    STATUS_CHOICES = (
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('bench', 'Bench'),
        ('maintenance', 'Maintenance'),
        ('retired', 'Retired'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='resources')
    resource_type = models.CharField(choices=RESOURCE_TYPE_CHOICES, max_length=15)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, help_text="Unique per company; auto-generated if blank")

    reference_source = models.CharField(choices=REFERENCE_SOURCE_CHOICES, max_length=20, default='internal',
                                        help_text="Which system owns the descriptive truth")
    reference_id = models.CharField(max_length=64, null=True, blank=True,
                                    help_text="PK in the source system (employee_id / asset id / item id / supplier id)")

    employee = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
        related_name='planning_resources', help_text="Set when resource_type=personnel",
    )
    unit_of_measure = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.PROTECT,
        related_name='planning_resources', help_text="For material/consumable resources",
    )
    is_consumable = models.BooleanField(default=False, help_text="Depletes on use (material/consumable)")
    default_calendar = models.ForeignKey(
        Calendar, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='resources', help_text="Availability template",
    )
    home_location_ref = models.CharField(max_length=100, null=True, blank=True, help_text="LocationModelSnapshot ref")
    department_ref = models.CharField(max_length=10, null=True, blank=True,
                                      help_text="From employee snapshot or org")
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='active')
    capacity_per_day = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        default=8, help_text="Hours/day (personnel/machine) or qty/day (material)",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource"
        verbose_name_plural = "Resources"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'resource_type', 'status']),
            models.Index(fields=['reference_source', 'reference_id']),
        ]

    def __str__(self):
        return f"Resource: {self.name} ({self.code}) | {self.resource_type}"


class Team(models.Model):
    """Logical grouping of resources."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='resource_teams')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, help_text="Unique per company; auto-generated if blank")
    lead = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='led_resource_teams',
    )
    department_ref = models.CharField(max_length=10, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Team"
        verbose_name_plural = "Teams"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]

    def __str__(self):
        return f"Team: {self.name} ({self.code})"


class TeamMember(models.Model):
    """Membership of a Resource in a Team."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='members')
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='team_memberships')
    role_in_team = models.CharField(max_length=100, null=True, blank=True)
    allocation_default = models.DecimalField(
        max_digits=5, decimal_places=2, default=100.00,
        help_text="Default allocation % when staffing this member from the team",
    )
    active_from = models.DateField(null=True, blank=True)
    active_to = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Team member"
        verbose_name_plural = "Team members"
        unique_together = [['team', 'resource']]
        indexes = [models.Index(fields=['team']), models.Index(fields=['resource'])]

    def __str__(self):
        return f"{self.resource.name} @ {self.team.name}"


class Skill(models.Model):
    """Skill catalogue (company-scoped)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='resource_skills')
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=50, help_text="Unique per company; auto-generated if blank")
    category = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Skill"
        verbose_name_plural = "Skills"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]

    def __str__(self):
        return f"Skill: {self.name} ({self.code})"


class ResourceSkill(models.Model):
    """Per-resource skill matrix entry."""

    PROFICIENCY_CHOICES = (
        ('beginner', 'Beginner'),
        ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'),
        ('expert', 'Expert'),
    )

    PROFICIENCY_SCORE_CHOICES = (
        (1, 'Beginner'),
        (2, 'Intermediate'),
        (3, 'Advanced'),
        (4, 'Expert'),
    )

    PROFICIENCY_SCORE_MAP = {
        'beginner': 1,
        'intermediate': 2,
        'advanced': 3,
        'expert': 4,
    }

    SOURCE_CHOICES = (
        ('hrm', 'HRM'),
        ('manual', 'Manual'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='skills')
    skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name='resource_skills')
    proficiency = models.CharField(choices=PROFICIENCY_CHOICES, max_length=15, default='intermediate')
    proficiency_score = models.SmallIntegerField(
        choices=PROFICIENCY_SCORE_CHOICES, default=2,
        help_text="Derived from proficiency",
    )
    certified = models.BooleanField(default=False)
    certified_until = models.DateField(null=True, blank=True)
    source = models.CharField(choices=SOURCE_CHOICES, max_length=10, default='manual')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource skill"
        verbose_name_plural = "Resource skills"
        unique_together = [['resource', 'skill']]
        indexes = [models.Index(fields=['resource']), models.Index(fields=['skill'])]

    def __str__(self):
        return f"{self.resource.name} · {self.skill.name} ({self.proficiency})"


class ResourceRate(models.Model):
    """Time-bounded cost rate for a resource."""

    RATE_TYPE_CHOICES = (
        ('standard', 'Standard'),
        ('overtime', 'Overtime'),
        ('weekend', 'Weekend'),
        ('holiday', 'Holiday'),
        ('shift_night', 'Night Shift'),
    )

    COST_BASIS_CHOICES = (
        ('hourly', 'Hourly'),
        ('daily', 'Daily'),
        ('per_unit', 'Per Unit'),
        ('fixed', 'Fixed'),
    )

    SOURCE_CHOICES = (
        ('hrm_payroll', 'HRM Payroll'),
        ('manual', 'Manual'),
        ('contract', 'Contract'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='rates')
    rate_type = models.CharField(choices=RATE_TYPE_CHOICES, max_length=15, default='standard')
    currency = models.CharField(max_length=3, default='BDT')
    hourly_rate = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
    )
    daily_rate = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
    )
    cost_basis = models.CharField(choices=COST_BASIS_CHOICES, max_length=10, default='hourly')
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    source = models.CharField(choices=SOURCE_CHOICES, max_length=15, default='manual')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource rate"
        verbose_name_plural = "Resource rates"
        ordering = ['resource', 'rate_type', '-effective_from']
        indexes = [models.Index(fields=['resource', 'rate_type', 'effective_from'])]

    def __str__(self):
        return f"{self.resource.name} · {self.rate_type} {self.hourly_rate}/{self.currency}"


class ResourceAvailability(models.Model):
    """
    Materialised per-day availability fact for a resource. One row per
    (resource, date). Rebuilt by the availability engine from the base calendar
    minus leave / holidays / maintenance / shift-off. The `source` records who
    last wrote the row so calendar rebuilds never clobber synced exceptions.
    """

    REASON_CHOICES = (
        ('working', 'Working'),
        ('leave', 'Leave'),
        ('holiday', 'Holiday'),
        ('maintenance', 'Maintenance'),
        ('shift_off', 'Shift Off'),
        ('public_holiday', 'Public Holiday'),
        ('partial', 'Partial'),
    )

    SOURCE_CHOICES = (
        ('calendar', 'Calendar'),
        ('hrm_leave', 'HRM Leave'),
        ('hrm_attendance', 'HRM Attendance'),
        ('asset_maintenance', 'Asset Maintenance'),
        ('manual', 'Manual'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='availabilities')
    date = models.DateField()
    available_hours = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
    )
    reason = models.CharField(choices=REASON_CHOICES, max_length=15, default='working')
    source = models.CharField(choices=SOURCE_CHOICES, max_length=20, default='calendar')
    reference_id = models.CharField(max_length=64, null=True, blank=True,
                                    help_text="Source record id (leave request / work order / attendance)")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource availability"
        verbose_name_plural = "Resource availability"
        ordering = ['resource', 'date']
        unique_together = [['resource', 'date']]
        indexes = [models.Index(fields=['resource', 'date'])]

    def __str__(self):
        return f"{self.resource.name} · {self.date} · {self.available_hours}h ({self.reason})"


class ResourceShift(models.Model):
    """Shift assignment for a shift-based resource on a given date."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='shift_assignments')
    shift = models.ForeignKey(CalendarShift, on_delete=models.PROTECT, related_name='resource_shifts')
    date = models.DateField()
    hrm_shift_ref = models.CharField(max_length=64, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource shift"
        verbose_name_plural = "Resource shifts"
        ordering = ['resource', 'date']
        unique_together = [['resource', 'date']]
        indexes = [models.Index(fields=['resource', 'date'])]

    def __str__(self):
        return f"{self.resource.name} · {self.date} · {self.shift.shift_name}"


class CapacityPlan(models.Model):
    """A period capacity-vs-demand plan for a scope (resource/team/department/company)."""

    SCOPE_CHOICES = (
        ('resource', 'Resource'),
        ('team', 'Team'),
        ('department', 'Department'),
        ('company', 'Company'),
    )

    PERIOD_CHOICES = (
        ('day', 'Day'),
        ('week', 'Week'),
        ('month', 'Month'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='capacity_plans')
    scope = models.CharField(choices=SCOPE_CHOICES, max_length=12)
    scope_ref = models.CharField(max_length=64, null=True, blank=True,
                                 help_text="Resource/Team id or department ref; blank for company scope")
    period = models.CharField(choices=PERIOD_CHOICES, max_length=8, default='day')
    start_date = models.DateField()
    end_date = models.DateField()

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Capacity plan"
        verbose_name_plural = "Capacity plans"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'scope', 'scope_ref'])]

    def __str__(self):
        return f"Capacity {self.scope}:{self.scope_ref} {self.start_date}→{self.end_date} ({self.period})"


class CapacityBucket(models.Model):
    """A single period bucket of available vs demanded hours within a CapacityPlan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(CapacityPlan, on_delete=models.CASCADE, related_name='buckets')
    resource = models.ForeignKey(Resource, null=True, blank=True, on_delete=models.CASCADE, related_name='capacity_buckets')
    bucket_date = models.DateField()
    available_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    demand_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    allocation_pct = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    overallocation_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    class Meta:
        verbose_name = "Capacity bucket"
        verbose_name_plural = "Capacity buckets"
        ordering = ['plan', 'bucket_date']
        indexes = [models.Index(fields=['plan', 'bucket_date'])]

    def __str__(self):
        return f"{self.bucket_date}: {self.demand_hours}/{self.available_hours}h"


class ResourceUtilisationFact(models.Model):
    """Time-series utilisation read model (per resource/period) for dashboards/reports/AI."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='utilisation_facts')
    period_date = models.DateField()
    available_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    allocated_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    actual_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    utilisation_pct = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    billable_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    bench_hours = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource utilisation fact"
        verbose_name_plural = "Resource utilisation facts"
        ordering = ['resource', 'period_date']
        unique_together = [['resource', 'period_date']]
        indexes = [models.Index(fields=['resource', 'period_date'])]

    def __str__(self):
        return f"{self.resource.name} · {self.period_date} · {self.utilisation_pct}%"


class ResourceConflict(models.Model):
    """A detected allocation conflict for a resource."""

    CONFLICT_TYPE_CHOICES = (
        ('overallocation', 'Overallocation'),
        ('double_booking', 'Double Booking'),
        ('leave_clash', 'Leave Clash'),
        ('maintenance_clash', 'Maintenance Clash'),
        ('skill_mismatch', 'Skill Mismatch'),
    )

    SEVERITY_CHOICES = (
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    )

    STATUS_CHOICES = (
        ('open', 'Open'),
        ('acknowledged', 'Acknowledged'),
        ('resolved', 'Resolved'),
        ('ignored', 'Ignored'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='conflicts')
    conflict_type = models.CharField(choices=CONFLICT_TYPE_CHOICES, max_length=20)
    period_start = models.DateField()
    period_end = models.DateField()
    severity = models.CharField(choices=SEVERITY_CHOICES, max_length=8, default='medium')
    detail = models.JSONField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=14, default='open')
    detected_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='resolved_resource_conflicts')

    class Meta:
        verbose_name = "Resource conflict"
        verbose_name_plural = "Resource conflicts"
        ordering = ['-detected_at']
        indexes = [
            models.Index(fields=['resource', 'status']),
            models.Index(fields=['conflict_type', 'severity']),
        ]

    def __str__(self):
        return f"{self.resource.name} · {self.conflict_type} ({self.severity}/{self.status})"


class ResourceRecommendation(models.Model):
    """
    Optimiser output: a ranked suggestion to assign / reallocate / level / hire /
    outsource a resource for a task or required skill. Produced by the heuristic
    engine now; the same rows are reused by AI (Phase 10) via ``generated_by='ml'``.
    """

    RECOMMENDATION_TYPE_CHOICES = (
        ('assign', 'Assign'),
        ('reallocate', 'Reallocate'),
        ('level', 'Level'),
        ('hire', 'Hire'),
        ('outsource', 'Outsource'),
    )

    STATUS_CHOICES = (
        ('suggested', 'Suggested'),
        ('accepted', 'Accepted'),
        ('dismissed', 'Dismissed'),
    )

    GENERATED_BY_CHOICES = (
        ('heuristic', 'Heuristic'),
        ('ml', 'ML'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task = models.ForeignKey(
        'planning_and_forecasting.ScheduleTask', null=True, blank=True,
        on_delete=models.CASCADE, related_name='resource_recommendations')
    required_skill = models.ForeignKey(Skill, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='recommendations')
    recommended_resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name='recommendations')
    score = models.DecimalField(max_digits=6, decimal_places=4, default=0, help_text="0–1 weighted fit")
    rationale = models.JSONField(null=True, blank=True)
    recommendation_type = models.CharField(choices=RECOMMENDATION_TYPE_CHOICES, max_length=12, default='assign')
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='suggested')
    generated_by = models.CharField(choices=GENERATED_BY_CHOICES, max_length=10, default='heuristic')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resource recommendation"
        verbose_name_plural = "Resource recommendations"
        ordering = ['-score', '-created_at']
        indexes = [
            models.Index(fields=['task', 'status']),
            models.Index(fields=['recommended_resource', 'status']),
        ]

    def __str__(self):
        return f"{self.recommendation_type}: {self.recommended_resource.name} ({self.score})"
