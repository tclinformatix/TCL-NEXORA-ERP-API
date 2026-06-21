import uuid
from django.db import models
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from system_manager.utils.model_utils import ModelSettings


class Portfolio(models.Model):
    """
    Top of the strategic hierarchy. A Portfolio groups Programs (and through
    them, Projects) under a single strategic owner for company-wide planning
    and health roll-up.
    """

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('on_hold', 'On Hold'),
        ('closed', 'Closed'),
        ('archived', 'Archived'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='portfolios')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, help_text="Unique per company; auto-generated if blank")
    description = models.TextField(null=True, blank=True)
    owner = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='owned_portfolios',
        help_text="Portfolio director"
    )
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='draft')
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_portfolios'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Portfolio"
        verbose_name_plural = "Portfolios"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return f"Portfolio: {self.name} ({self.code}) | {self.status}"


class Program(models.Model):
    """
    A Program groups related Projects sharing an objective/benefit. May sit
    under a Portfolio or stand alone.
    """

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('on_hold', 'On Hold'),
        ('closed', 'Closed'),
        ('archived', 'Archived'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    portfolio = models.ForeignKey(
        Portfolio, null=True, blank=True, on_delete=models.PROTECT, related_name='programs'
    )
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='programs')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, help_text="Unique per company; auto-generated if blank")
    description = models.TextField(null=True, blank=True)
    manager = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='managed_programs'
    )
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='draft')
    strategic_intent = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_programs'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Program"
        verbose_name_plural = "Programs"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['portfolio']),
        ]

    def __str__(self):
        return f"Program: {self.name} ({self.code}) | {self.status}"


class ProgramProject(models.Model):
    """
    Link table associating an existing Project with a Program (ordered).
    Avoids modifying the Project model and allows flexible re-parenting.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name='program_projects')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='program_links')
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Program Project"
        verbose_name_plural = "Program Projects"
        ordering = ['program', 'sort_order']
        unique_together = [['program', 'project']]
        indexes = [
            models.Index(fields=['program']),
            models.Index(fields=['project']),
        ]

    def __str__(self):
        return f"{self.program.name} ↔ {self.project.project_name}"


class BusinessUnit(models.Model):
    """Reference: organisational business unit a project may roll up to."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='business_units')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50)
    head = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='headed_business_units'
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Business Unit"
        verbose_name_plural = "Business Units"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]

    def __str__(self):
        return f"BU: {self.name} ({self.code})"


class ProjectCategory(models.Model):
    """Reference: self-parenting category tree for classifying projects."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='project_categories')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50)
    parent_category = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='subcategories'
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Category"
        verbose_name_plural = "Project Categories"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]

    def __str__(self):
        return f"Category: {self.name} ({self.code})"


class StrategicGoal(models.Model):
    """A strategic objective projects can be aligned to (for benefit tracking)."""

    STATUS_CHOICES = (
        ('active', 'Active'),
        ('achieved', 'Achieved'),
        ('missed', 'Missed'),
        ('deferred', 'Deferred'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='strategic_goals')
    portfolio = models.ForeignKey(
        Portfolio, null=True, blank=True, on_delete=models.SET_NULL, related_name='strategic_goals'
    )
    title = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)
    target_metric = models.CharField(max_length=200, null=True, blank=True)
    target_value = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES,
        null=True, blank=True
    )
    unit = models.CharField(max_length=50, null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='active')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_strategic_goals'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Strategic Goal"
        verbose_name_plural = "Strategic Goals"
        ordering = ['company', 'title']
        indexes = [
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return f"Goal: {self.title} | {self.status}"


class ProjectStrategicAlignment(models.Model):
    """Links a Project to a StrategicGoal with a contribution weight."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='strategic_alignments')
    strategic_goal = models.ForeignKey(StrategicGoal, on_delete=models.CASCADE, related_name='project_alignments')
    contribution_weight = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    notes = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Strategic Alignment"
        verbose_name_plural = "Project Strategic Alignments"
        unique_together = [['project', 'strategic_goal']]

    def __str__(self):
        return f"{self.project.project_name} → {self.strategic_goal.title} ({self.contribution_weight})"


class ProjectPlanningProfile(models.Model):
    """
    1:1 planning extension of an existing Project. Holds planning attributes
    (program, category, business unit, priority, planned window, RAG health)
    without modifying the core Project model.
    """

    PRIORITY_CHOICES = (
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    )

    HEALTH_CHOICES = (
        ('green', 'Green'),
        ('amber', 'Amber'),
        ('red', 'Red'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name='planning_profile')
    program = models.ForeignKey(
        Program, null=True, blank=True, on_delete=models.SET_NULL, related_name='planning_profiles'
    )
    category = models.ForeignKey(
        ProjectCategory, null=True, blank=True, on_delete=models.SET_NULL, related_name='planning_profiles'
    )
    business_unit = models.ForeignKey(
        BusinessUnit, null=True, blank=True, on_delete=models.SET_NULL, related_name='planning_profiles'
    )
    department_ref_id = models.CharField(max_length=20, null=True, blank=True)
    priority = models.CharField(choices=PRIORITY_CHOICES, max_length=10, default='medium')
    planned_start = models.DateField(null=True, blank=True)
    planned_end = models.DateField(null=True, blank=True)
    health = models.CharField(choices=HEALTH_CHOICES, max_length=10, default='green')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_planning_profiles'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Planning Profile"
        verbose_name_plural = "Project Planning Profiles"
        indexes = [
            models.Index(fields=['program']),
            models.Index(fields=['priority']),
            models.Index(fields=['health']),
        ]

    def __str__(self):
        return f"PlanningProfile: {self.project.project_name} | {self.priority}/{self.health}"


class PlanningTemplate(models.Model):
    """Reusable project / WBS / schedule template."""

    TEMPLATE_TYPE_CHOICES = (
        ('project', 'Project'),
        ('wbs', 'WBS'),
        ('schedule', 'Schedule'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='planning_templates')
    name = models.CharField(max_length=200)
    template_type = models.CharField(choices=TEMPLATE_TYPE_CHOICES, max_length=15, default='wbs')
    category = models.ForeignKey(
        ProjectCategory, null=True, blank=True, on_delete=models.SET_NULL, related_name='planning_templates'
    )
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_planning_templates'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Planning Template"
        verbose_name_plural = "Planning Templates"
        ordering = ['company', 'name']
        unique_together = [['company', 'name']]

    def __str__(self):
        return f"Template: {self.name} [{self.template_type}]"


class PlanningTemplateItem(models.Model):
    """A node inside a PlanningTemplate; materialised into ScheduleTasks on instantiation."""

    ITEM_TYPE_CHOICES = (
        ('summary', 'Summary'),
        ('work_package', 'Work Package'),
        ('activity', 'Activity'),
        ('milestone', 'Milestone'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(PlanningTemplate, on_delete=models.CASCADE, related_name='items')
    parent_item = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='children'
    )
    item_type = models.CharField(choices=ITEM_TYPE_CHOICES, max_length=15, default='activity')
    name = models.CharField(max_length=200)
    wbs_code = models.CharField(max_length=50, null=True, blank=True)
    default_duration_days = models.PositiveIntegerField(default=1)
    default_offset_days = models.IntegerField(default=0, help_text="Offset from template start")
    sort_order = models.PositiveIntegerField(default=0)
    default_role = models.CharField(max_length=100, null=True, blank=True)

    class Meta:
        verbose_name = "Planning Template Item"
        verbose_name_plural = "Planning Template Items"
        ordering = ['template', 'sort_order']

    def __str__(self):
        return f"{self.template.name} | {self.name} [{self.item_type}]"
