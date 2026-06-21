"""
Planning & Forecasting — Phase 5 Risk Management models (Part 1: taxonomy + register).

Project/program/portfolio risk governance. A configurable ``RiskMatrixConfig``
(per company) drives probability×impact scoring so the matrix/heatmap are never
hard-coded; ``RiskCategory`` is the reference taxonomy; ``Risk`` is the register
row carrying inherent/residual scoring, ownership, status, and the
schedule/cost-impact figures that feed Phase 4 (DelayEvent) and Phase 3 (exposure).

Responses, escalation, issues, assumptions/constraints/dependencies, RCA and
lessons-learned arrive in later parts (Parts 2-4) — kept in this same module file.

Design rule (SDD): planning stores its *own* planned figures + the *reference id*
of any actual; people are referenced only through ``EmployeeModelSnapshot``.
"""

import uuid

from django.db import models
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from system_manager.utils.model_utils import ModelSettings


# ---- shared choices ---------------------------------------------------------
RISK_LEVEL_CHOICES = (
    ('portfolio', 'Portfolio'),
    ('program', 'Program'),
    ('project', 'Project'),
    ('task', 'Task'),
)

RISK_TYPE_CHOICES = (
    ('threat', 'Threat'),
    ('opportunity', 'Opportunity'),
)

RISK_STATUS_CHOICES = (
    ('identified', 'Identified'),
    ('assessed', 'Assessed'),
    ('planned', 'Planned'),
    ('in_treatment', 'In Treatment'),
    ('mitigated', 'Mitigated'),
    ('occurred', 'Occurred'),
    ('closed', 'Closed'),
    ('accepted', 'Accepted'),
)

RESPONSE_STRATEGY_CHOICES = (
    ('avoid', 'Avoid'),
    ('transfer', 'Transfer'),
    ('mitigate', 'Mitigate'),
    ('accept', 'Accept'),
    ('exploit', 'Exploit'),
    ('enhance', 'Enhance'),
    ('share', 'Share'),
)

PRIORITY_CHOICES = (
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
    ('critical', 'Critical'),
)

SCORING_METHOD_CHOICES = (
    ('multiplicative', 'Multiplicative (probability × impact)'),
    ('additive', 'Additive (probability + impact)'),
)


class RiskMatrixConfig(models.Model):
    """
    Configurable probability/impact scales per company so the matrix/heatmap and
    scoring are data-driven, not hard-coded. ``probability_levels`` /
    ``impact_levels`` are ordered JSON lists, e.g.
    ``[{"level": 1, "label": "Rare", "value": 0.1}, ...]``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='risk_matrix_configs')
    name = models.CharField(max_length=150)
    probability_levels = models.JSONField(default=list, help_text='[{"level":1,"label":"Rare","value":0.1}, ...]')
    impact_levels = models.JSONField(default=list, help_text='[{"level":1,"label":"Minor","value":0.1}, ...]')
    scoring = models.CharField(choices=SCORING_METHOD_CHOICES, max_length=15, default='multiplicative')

    threshold_low = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                         decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    threshold_medium = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                            decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    threshold_high = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                          decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    threshold_critical = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                              decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    is_default = models.BooleanField(default=False, help_text="The company's active matrix")

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_risk_matrix_configs'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Risk Matrix Config"
        verbose_name_plural = "Risk Matrix Configs"
        ordering = ['company', 'name']
        indexes = [
            models.Index(fields=['company', 'is_default']),
        ]

    def __str__(self):
        flag = ' [default]' if self.is_default else ''
        return f"RiskMatrix: {self.name}{flag}"


class RiskCategory(models.Model):
    """Company reference taxonomy (Technical, Financial, Schedule, Safety, ...)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='risk_categories')
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=50)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Risk Category"
        verbose_name_plural = "Risk Categories"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'is_active']),
        ]

    def __str__(self):
        return f"RiskCategory: {self.name} ({self.code})"


class Risk(models.Model):
    """
    The risk register row. Scoped to portfolio/program/project/task (one of the
    scope FKs is set per ``level``). Inherent score is computed pre-response and
    the residual score post-response, both via the active ``RiskMatrixConfig``;
    ``priority`` is bucketed from the score against the config thresholds.

    Signatory task (Part 2): ``submit-acceptance`` routes this row through the
    generic Signatory Engine — hence ``get_notification_id`` / ``get_approval_version``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='risks')
    risk_ref = models.CharField(max_length=50, help_text="Auto RISK-#### per company")

    level = models.CharField(choices=RISK_LEVEL_CHOICES, max_length=10, default='project')
    portfolio = models.ForeignKey(
        'planning_and_forecasting.Portfolio', null=True, blank=True, on_delete=models.SET_NULL, related_name='risks'
    )
    program = models.ForeignKey(
        'planning_and_forecasting.Program', null=True, blank=True, on_delete=models.SET_NULL, related_name='risks'
    )
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='risks')
    task = models.ForeignKey(
        'planning_and_forecasting.ScheduleTask', null=True, blank=True, on_delete=models.SET_NULL, related_name='risks'
    )

    category = models.ForeignKey(RiskCategory, null=True, blank=True, on_delete=models.SET_NULL, related_name='risks')
    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    risk_type = models.CharField(choices=RISK_TYPE_CHOICES, max_length=12, default='threat')
    cause = models.TextField(null=True, blank=True, help_text="Root cause (for RCA chain)")
    effect = models.TextField(null=True, blank=True, help_text="Consequence if it occurs")

    # ---- assessment (inherent / pre-response) ----
    probability_level = models.PositiveSmallIntegerField(default=1, help_text="From the config probability scale")
    impact_level = models.PositiveSmallIntegerField(default=1, help_text="From the config impact scale")
    impact_areas = models.JSONField(default=dict, blank=True,
                                    help_text='{"schedule": .., "cost": .., "quality": .., "safety": ..}')
    inherent_score = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                         decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    schedule_impact_days = models.IntegerField(default=0, help_text="Feeds Phase 4 DelayEvent")
    cost_impact_amount = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                             decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
                                             help_text="Base currency; surfaces to Phase 3 exposure")

    status = models.CharField(choices=RISK_STATUS_CHOICES, max_length=15, default='identified')
    response_strategy = models.CharField(choices=RESPONSE_STRATEGY_CHOICES, max_length=10, null=True, blank=True)

    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_risks',
        help_text="Risk owner (required to leave 'identified')"
    )
    identified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='identified_risks'
    )
    identified_date = models.DateField(null=True, blank=True)
    review_date = models.DateField(null=True, blank=True)
    next_review_date = models.DateField(null=True, blank=True, help_text="Drives Celery review reminders")

    # ---- residual (post-response) ----
    residual_probability_level = models.PositiveSmallIntegerField(null=True, blank=True)
    residual_impact_level = models.PositiveSmallIntegerField(null=True, blank=True)
    residual_score = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                         decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    priority = models.CharField(choices=PRIORITY_CHOICES, max_length=10, default='low',
                                help_text="Derived from score + config thresholds")

    # ---- acceptance (Part 2 signatory) ----
    acceptance_justification = models.TextField(null=True, blank=True,
                                                help_text="Required when response_strategy='accept'")
    closure_reason = models.TextField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_risks'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Risk"
        verbose_name_plural = "Risks"
        ordering = ['-created_at']
        unique_together = [['company', 'risk_ref']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'priority']),
            models.Index(fields=['level']),
        ]

    def __str__(self):
        return f"{self.risk_ref}: {self.title} ({self.status}/{self.priority})"

    # ---- Signatory Engine contract (used from Part 2) ----
    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """Risk is not versioned — it is its own approval task."""
        return self


# ---- Part 2 choices ---------------------------------------------------------
RESPONSE_KIND_CHOICES = (
    ('mitigation', 'Mitigation'),
    ('contingency', 'Contingency'),
    ('fallback', 'Fallback'),
)

RESPONSE_STATUS_CHOICES = (
    ('planned', 'Planned'),
    ('in_progress', 'In Progress'),
    ('done', 'Done'),
    ('overdue', 'Overdue'),
    ('cancelled', 'Cancelled'),
)

APPROVAL_STATUS_CHOICES = (
    ('not_submitted', 'Not Submitted'),
    ('submitted', 'Submitted'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
)

EFFECTIVENESS_CHOICES = (
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
)


class RiskResponse(models.Model):
    """
    An actionable mitigation / contingency / fallback plan for a risk. Response
    sign-off is routed through the generic Signatory Engine (this model is a
    signatory *task*) — ``approval_status`` tracks the sign-off independently of
    the execution ``status``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    risk = models.ForeignKey(Risk, on_delete=models.CASCADE, related_name='responses')
    response_kind = models.CharField(choices=RESPONSE_KIND_CHOICES, max_length=12, default='mitigation')
    action_description = models.TextField()
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_risk_responses'
    )
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=RESPONSE_STATUS_CHOICES, max_length=12, default='planned')
    approval_status = models.CharField(choices=APPROVAL_STATUS_CHOICES, max_length=15, default='not_submitted')
    cost_estimate = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,
                                        decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    effectiveness = models.CharField(choices=EFFECTIVENESS_CHOICES, max_length=10, null=True, blank=True)
    trigger_condition = models.TextField(null=True, blank=True, help_text="For contingency/fallback responses")

    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_risk_responses'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Risk Response"
        verbose_name_plural = "Risk Responses"
        ordering = ['risk', 'due_date']
        indexes = [
            models.Index(fields=['risk', 'status']),
            models.Index(fields=['approval_status']),
        ]

    def __str__(self):
        return f"{self.response_kind} for {self.risk_id} ({self.status})"

    # ---- Signatory Engine contract ----
    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        return self


class RiskEscalation(models.Model):
    """
    Escalation trail for a risk (and, from Part 4, an issue). Records who escalated
    to whom, the priority before/after, and acknowledgement/resolution.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    risk = models.ForeignKey(Risk, on_delete=models.CASCADE, related_name='escalations')
    issue = models.ForeignKey(
        'planning_and_forecasting.Issue', null=True, blank=True,
        on_delete=models.CASCADE, related_name='escalations'
    )

    escalated_from = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='risk_escalations_from'
    )
    escalated_to = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='risk_escalations_to'
    )
    reason = models.TextField(null=True, blank=True)
    level_before = models.CharField(max_length=10, null=True, blank=True, help_text="Priority before escalation")
    level_after = models.CharField(max_length=10, null=True, blank=True, help_text="Priority after escalation")

    escalated_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolution = models.TextField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Risk Escalation"
        verbose_name_plural = "Risk Escalations"
        ordering = ['-escalated_at']
        indexes = [
            models.Index(fields=['risk', 'escalated_at']),
        ]

    def __str__(self):
        return f"Escalation of {self.risk_id} ({self.level_before}→{self.level_after})"


# ===================================================================
# Part 4 — Issues, logs (assumptions/constraints/dependencies), RCA, lessons
# ===================================================================

class _ScopedPlanningItem(models.Model):
    """
    Abstract base for scope-linked governance logs (Issue / Assumption / Constraint /
    PlanningDependency). One scope FK is set per ``level`` — same shape as ``Risk``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='%(class)ss')
    level = models.CharField(choices=RISK_LEVEL_CHOICES, max_length=10, default='project')
    portfolio = models.ForeignKey(
        'planning_and_forecasting.Portfolio', null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)ss'
    )
    program = models.ForeignKey(
        'planning_and_forecasting.Program', null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)ss'
    )
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='%(class)ss')
    task = models.ForeignKey(
        'planning_and_forecasting.ScheduleTask', null=True, blank=True, on_delete=models.SET_NULL, related_name='%(class)ss'
    )
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_%(class)ss'
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_%(class)ss'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Issue(_ScopedPlanningItem):
    """Realised problem register. A ``Risk`` that occurs may spawn a linked Issue."""

    SEVERITY_CHOICES = (
        ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical'),
    )
    STATUS_CHOICES = (
        ('open', 'Open'), ('in_progress', 'In Progress'), ('resolved', 'Resolved'),
        ('closed', 'Closed'), ('escalated', 'Escalated'),
    )

    issue_ref = models.CharField(max_length=50, help_text="Auto ISSUE-#### per company")
    source_risk = models.ForeignKey(Risk, null=True, blank=True, on_delete=models.SET_NULL, related_name='issues')
    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    severity = models.CharField(choices=SEVERITY_CHOICES, max_length=10, default='medium')
    priority = models.CharField(choices=PRIORITY_CHOICES, max_length=10, default='medium')
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='open')
    raised_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='raised_issues'
    )
    raised_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    resolution = models.TextField(null=True, blank=True)
    resolved_date = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Issue"
        verbose_name_plural = "Issues"
        ordering = ['-created_at']
        unique_together = [['company', 'issue_ref']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'severity']),
        ]

    def __str__(self):
        return f"{self.issue_ref}: {self.title} ({self.status})"


class Assumption(_ScopedPlanningItem):
    """A planning assumption tracked for validity."""

    VALIDITY_CHOICES = (
        ('valid', 'Valid'), ('invalidated', 'Invalidated'), ('pending', 'Pending'),
    )
    STATUS_CHOICES = (('open', 'Open'), ('closed', 'Closed'))

    statement = models.TextField()
    validity = models.CharField(choices=VALIDITY_CHOICES, max_length=12, default='pending')
    impact_if_false = models.TextField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='open')

    class Meta:
        verbose_name = "Assumption"
        verbose_name_plural = "Assumptions"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'validity'])]

    def __str__(self):
        return f"Assumption ({self.validity}): {self.statement[:40]}"


class Constraint(_ScopedPlanningItem):
    """A planning constraint (time/cost/scope/resource/regulatory/technical)."""

    CONSTRAINT_TYPE_CHOICES = (
        ('time', 'Time'), ('cost', 'Cost'), ('scope', 'Scope'), ('resource', 'Resource'),
        ('regulatory', 'Regulatory'), ('technical', 'Technical'),
    )
    SEVERITY_CHOICES = (
        ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical'),
    )
    STATUS_CHOICES = (('active', 'Active'), ('lifted', 'Lifted'))

    constraint_type = models.CharField(choices=CONSTRAINT_TYPE_CHOICES, max_length=12, default='time')
    description = models.TextField()
    severity = models.CharField(choices=SEVERITY_CHOICES, max_length=10, default='medium')
    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='active')

    class Meta:
        verbose_name = "Constraint"
        verbose_name_plural = "Constraints"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'constraint_type'])]

    def __str__(self):
        return f"Constraint ({self.constraint_type}): {self.description[:40]}"


class PlanningDependency(_ScopedPlanningItem):
    """An external / cross-project dependency log."""

    DEPENDENCY_TYPE_CHOICES = (
        ('internal', 'Internal'), ('external', 'External'),
        ('cross_project', 'Cross-Project'), ('vendor', 'Vendor'),
    )
    STATUS_CHOICES = (
        ('pending', 'Pending'), ('met', 'Met'), ('at_risk', 'At Risk'), ('breached', 'Breached'),
    )

    dependency_type = models.CharField(choices=DEPENDENCY_TYPE_CHOICES, max_length=14, default='external')
    depends_on_ref = models.CharField(max_length=120, null=True, blank=True,
                                      help_text="External reference / other project / vendor")
    description = models.TextField()
    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='pending')
    needed_by_date = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = "Planning Dependency"
        verbose_name_plural = "Planning Dependencies"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status'])]

    def __str__(self):
        return f"Dependency ({self.dependency_type}/{self.status}): {self.description[:40]}"


class RootCauseAnalysis(models.Model):
    """
    Structured RCA attached to any Risk / Issue (and, from Phase 7, an NCR) via a
    GenericForeignKey, so the same analysis machinery is shared across governance engines.
    """

    METHOD_CHOICES = (
        ('5whys', '5 Whys'), ('fishbone', 'Fishbone (Ishikawa)'), ('fault_tree', 'Fault Tree'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='root_cause_analyses')
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='rca_entries')
    object_id = models.CharField(max_length=64)
    content_object = GenericForeignKey('content_type', 'object_id')

    method = models.CharField(choices=METHOD_CHOICES, max_length=12, default='5whys')
    analysis = models.JSONField(default=dict, blank=True, help_text="Structured whys / fishbone categories")
    root_cause = models.TextField(null=True, blank=True)
    corrective_action = models.TextField(null=True, blank=True)
    preventive_action = models.TextField(null=True, blank=True)
    analyst = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='rca_analyses'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_rca_entries'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Root Cause Analysis"
        verbose_name_plural = "Root Cause Analyses"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"RCA[{self.method}] for {self.content_type}:{self.object_id}"


class LessonLearned(models.Model):
    """Reusable knowledge capture, searchable across projects."""

    SOURCE_TYPE_CHOICES = (
        ('risk', 'Risk'), ('issue', 'Issue'), ('milestone', 'Milestone'),
        ('project_closure', 'Project Closure'), ('defect', 'Defect'),
    )
    VISIBILITY_CHOICES = (
        ('project', 'Project'), ('program', 'Program'), ('company', 'Company'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='lessons_learned')
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name='lessons_learned')
    source_type = models.CharField(choices=SOURCE_TYPE_CHOICES, max_length=18, default='risk')
    source_ref = models.CharField(max_length=120, null=True, blank=True)
    category = models.ForeignKey(RiskCategory, null=True, blank=True, on_delete=models.SET_NULL, related_name='lessons_learned')
    title = models.CharField(max_length=255)
    what_happened = models.TextField(null=True, blank=True)
    what_went_well = models.TextField(null=True, blank=True)
    what_to_improve = models.TextField(null=True, blank=True)
    recommendation = models.TextField(null=True, blank=True)
    tags = models.JSONField(default=list, blank=True)
    visibility = models.CharField(choices=VISIBILITY_CHOICES, max_length=10, default='company')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_lessons_learned'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lesson Learned"
        verbose_name_plural = "Lessons Learned"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'source_type']),
            models.Index(fields=['visibility']),
        ]

    def __str__(self):
        return f"Lesson: {self.title}"
