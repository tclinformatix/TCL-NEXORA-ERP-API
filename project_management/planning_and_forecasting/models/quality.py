"""
Planning & Forecasting — Phase 7 Quality Planning models (Part 1: standards,
plans, acceptance criteria).

Project/deliverable-level quality governance. ``QualityStandard`` is the
per-company reference master of specs the work must meet; ``QualityPlan`` is the
per-project/program plan that bundles standards + policy; ``AcceptanceCriterion``
attaches measurable, gate-able criteria to any planning entity (Deliverable /
ScopeItem / ScheduleTask / Milestone) via a ``GenericForeignKey``.

This layer is *project*-level quality. Material/GRN-level QC already ships in
``inventory_management.quality_control`` — Phase 7 *links* to it (Part 3
``Inspection.linked_qc_ref``) rather than duplicating it.

Inspection/test plans, checklists, defects, NCR/CAPA, audit findings and quality
KPIs arrive in later parts (Parts 2-6) — kept in this same models package.

Design rule (SDD): planning stores its *own* planned figures + the *reference id*
of any actual; people are referenced only through ``EmployeeModelSnapshot``.
"""

import uuid

from django.db import models
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.model_utils import ModelSettings
from project_management.models import Project

from .risk import _ScopedPlanningItem, RootCauseAnalysis


# ---- shared choices ---------------------------------------------------------
STANDARD_BODY_CHOICES = (
    ('iso', 'ISO'),
    ('astm', 'ASTM'),
    ('internal', 'Internal'),
    ('client', 'Client'),
    ('regulatory', 'Regulatory'),
    ('other', 'Other'),
)

QUALITY_PLAN_STATUS_CHOICES = (
    ('draft', 'Draft'),
    ('active', 'Active'),
    ('archived', 'Archived'),
)

VERIFICATION_METHOD_CHOICES = (
    ('inspection', 'Inspection'),
    ('test', 'Test'),
    ('demonstration', 'Demonstration'),
    ('analysis', 'Analysis'),
    ('document', 'Document Review'),
)

ACCEPTANCE_STATUS_CHOICES = (
    ('pending', 'Pending'),
    ('met', 'Met'),
    ('not_met', 'Not Met'),
    ('waived', 'Waived'),
)

DEFECT_SEVERITY_CHOICES = (
    ('cosmetic', 'Cosmetic'),
    ('minor', 'Minor'),
    ('major', 'Major'),
    ('critical', 'Critical'),
    ('blocker', 'Blocker'),
)

DEFECT_TYPE_CHOICES = (
    ('design', 'Design'),
    ('workmanship', 'Workmanship'),
    ('material', 'Material'),
    ('process', 'Process'),
    ('documentation', 'Documentation'),
)

DEFECT_STATUS_CHOICES = (
    ('open', 'Open'),
    ('assigned', 'Assigned'),
    ('in_progress', 'In Progress'),
    ('fixed', 'Fixed'),
    ('verified', 'Verified'),
    ('closed', 'Closed'),
    ('rejected', 'Rejected'),
    ('reopened', 'Reopened'),
)

DEFECT_FOUND_IN_CHOICES = (
    ('inspection', 'Inspection'),
    ('test', 'Test'),
    ('review', 'Review'),
    ('field', 'Field'),
    ('audit', 'Audit'),
)

INSPECTION_TYPE_CHOICES = (
    ('incoming', 'Incoming'),
    ('in_process', 'In Process'),
    ('final', 'Final'),
    ('pre_handover', 'Pre-Handover'),
)

TEST_TYPE_CHOICES = (
    ('unit', 'Unit'),
    ('integration', 'Integration'),
    ('performance', 'Performance'),
    ('safety', 'Safety'),
    ('uat', 'UAT'),
    ('field', 'Field'),
)

INSPECTION_RESULT_CHOICES = (
    ('accepted', 'Accepted'),
    ('accepted_with_remarks', 'Accepted with Remarks'),
    ('rework', 'Rework'),
    ('rejected', 'Rejected'),
)

PRIORITY_CHOICES = (
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
)

CHECKLIST_KIND_CHOICES = (
    ('qa', 'Quality Assurance'),
    ('qc', 'Quality Control'),
)

CHECKLIST_RESPONSE_TYPE_CHOICES = (
    ('pass_fail', 'Pass / Fail'),
    ('yes_no', 'Yes / No'),
    ('numeric', 'Numeric'),
    ('text', 'Text'),
    ('rating', 'Rating'),
)

CHECKLIST_RUN_RESULT_CHOICES = (
    ('pass', 'Pass'),
    ('fail', 'Fail'),
    ('conditional', 'Conditional'),
)

NCR_DISPOSITION_CHOICES = (
    ('use_as_is', 'Use As Is'),
    ('rework', 'Rework'),
    ('repair', 'Repair'),
    ('reject', 'Reject'),
    ('regrade', 'Regrade'),
    ('return', 'Return'),
)

NCR_STATUS_CHOICES = (
    ('open', 'Open'),
    ('under_review', 'Under Review'),
    ('disposition_approved', 'Disposition Approved'),
    ('capa_pending', 'CAPA Pending'),
    ('closed', 'Closed'),
    ('void', 'Void'),
)

CAPA_KIND_CHOICES = (
    ('corrective', 'Corrective'),
    ('preventive', 'Preventive'),
)

CAPA_STATUS_CHOICES = (
    ('planned', 'Planned'),
    ('in_progress', 'In Progress'),
    ('implemented', 'Implemented'),
    ('verified', 'Verified'),
    ('closed', 'Closed'),
    ('overdue', 'Overdue'),
)

CAPA_EFFECTIVENESS_CHOICES = (
    ('pending', 'Pending'),
    ('effective', 'Effective'),
    ('ineffective', 'Ineffective'),
)

AUDIT_FINDING_TYPE_CHOICES = (
    ('major_nc', 'Major Non-Conformance'),
    ('minor_nc', 'Minor Non-Conformance'),
    ('observation', 'Observation'),
    ('opportunity', 'Opportunity for Improvement'),
)

AUDIT_FINDING_STATUS_CHOICES = (
    ('open', 'Open'),
    ('in_progress', 'In Progress'),
    ('closed', 'Closed'),
    ('void', 'Void'),
)


class QualityStandard(models.Model):
    """Per-company reference master of standards/specs the project must meet."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='quality_standards')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50)
    standard_body = models.CharField(choices=STANDARD_BODY_CHOICES, max_length=12, default='internal')
    reference_no = models.CharField(max_length=120, null=True, blank=True, help_text="e.g. ISO 9001:2015")
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_quality_standards'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Quality Standard"
        verbose_name_plural = "Quality Standards"
        ordering = ['company', 'name']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'is_active']),
        ]

    def __str__(self):
        return f"QualityStandard: {self.name} ({self.code}) [{self.standard_body}]"


class QualityPlan(_ScopedPlanningItem):
    """
    Per-project/program quality plan: bundles the governing standards, the quality
    policy and ownership. Reuses ``_ScopedPlanningItem`` (company/level/portfolio/
    program/project/task/owner/created_by) — quality plans are normally scoped to a
    project or program.
    """

    title = models.CharField(max_length=200)
    objective = models.TextField(null=True, blank=True)
    standards = models.ManyToManyField(QualityStandard, blank=True, related_name='quality_plans')
    quality_policy = models.TextField(null=True, blank=True)
    status = models.CharField(choices=QUALITY_PLAN_STATUS_CHOICES, max_length=10, default='draft')

    class Meta:
        verbose_name = "Quality Plan"
        verbose_name_plural = "Quality Plans"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return f"QualityPlan: {self.title} [{self.status}]"


class AcceptanceCriterion(models.Model):
    """
    A measurable, gate-able acceptance criterion attached to any planning entity
    (Deliverable / ScopeItem / ScheduleTask / Milestone) via a GenericForeignKey.
    Mandatory criteria gate Phase-1 acceptance (see ``engine_core.quality.acceptance``).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quality_plan = models.ForeignKey(
        QualityPlan, null=True, blank=True, on_delete=models.SET_NULL, related_name='acceptance_criteria'
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='acceptance_criteria')
    object_id = models.CharField(max_length=64)
    content_object = GenericForeignKey('content_type', 'object_id')

    criterion = models.TextField(help_text="The acceptance statement to be verified")
    metric = models.CharField(max_length=200, null=True, blank=True, help_text="What is measured")
    target_value = models.CharField(max_length=120, null=True, blank=True)
    tolerance = models.CharField(max_length=120, null=True, blank=True)
    unit = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='acceptance_criteria', help_text="Unit of the metric/target"
    )
    method = models.CharField(choices=VERIFICATION_METHOD_CHOICES, max_length=15, default='inspection')
    mandatory = models.BooleanField(default=True)
    status = models.CharField(choices=ACCEPTANCE_STATUS_CHOICES, max_length=10, default='pending')

    verified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='verified_acceptance_criteria'
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_acceptance_criteria'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Acceptance Criterion"
        verbose_name_plural = "Acceptance Criteria"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
            models.Index(fields=['status', 'mandatory']),
        ]

    def __str__(self):
        return f"AcceptanceCriterion[{self.status}] for {self.content_type}:{self.object_id}"


class Defect(models.Model):
    """
    A defect / observation. May be scoped (GenericFK) to a Deliverable / ScheduleTask
    / Inspection (Part 3) or stand alone (company-level field/audit finding). Carries
    a state machine (see ``engine_core.quality.defect_state``) and an optional RCA.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='quality_defects')
    defect_ref = models.CharField(max_length=50, help_text="Auto DEF-#### per company")

    # Optional scope target (Deliverable / ScheduleTask / Inspection / ...).
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='quality_defects'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    severity = models.CharField(choices=DEFECT_SEVERITY_CHOICES, max_length=10, default='minor')
    defect_type = models.CharField(choices=DEFECT_TYPE_CHOICES, max_length=15, default='workmanship')
    status = models.CharField(choices=DEFECT_STATUS_CHOICES, max_length=12, default='open')
    found_in = models.CharField(choices=DEFECT_FOUND_IN_CHOICES, max_length=12, default='inspection')

    reported_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='reported_defects'
    )
    assigned_to = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='assigned_defects'
    )
    found_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    resolved_date = models.DateField(null=True, blank=True)

    rca = models.ForeignKey(
        RootCauseAnalysis, null=True, blank=True, on_delete=models.SET_NULL, related_name='defects'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_defects'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Defect"
        verbose_name_plural = "Defects"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['severity']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"Defect {self.defect_ref} [{self.severity}/{self.status}]: {self.title[:40]}"


class InspectionPlan(models.Model):
    """Planned inspection regime (what/when to inspect) for a scope target."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='inspection_plans')
    quality_plan = models.ForeignKey(
        QualityPlan, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspection_plans'
    )
    # Optional scope target (Deliverable / ScopeItem / ScheduleTask / Milestone).
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspection_plans'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    title = models.CharField(max_length=200)
    inspection_type = models.CharField(choices=INSPECTION_TYPE_CHOICES, max_length=15, default='in_process')
    frequency = models.CharField(max_length=120, null=True, blank=True, help_text="e.g. each pour / weekly")
    standard = models.ForeignKey(
        QualityStandard, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspection_plans'
    )
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_inspection_plans'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_inspection_plans'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Inspection Plan"
        verbose_name_plural = "Inspection Plans"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'inspection_type'])]

    def __str__(self):
        return f"InspectionPlan: {self.title} [{self.inspection_type}]"


class InspectionItem(models.Model):
    """A checkpoint line within an inspection plan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(InspectionPlan, on_delete=models.CASCADE, related_name='items')
    description = models.TextField()
    acceptance_criterion = models.ForeignKey(
        AcceptanceCriterion, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspection_items'
    )
    method = models.CharField(choices=VERIFICATION_METHOD_CHOICES, max_length=15, default='inspection')
    sequence = models.PositiveIntegerField(default=0)
    mandatory = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Inspection Item"
        verbose_name_plural = "Inspection Items"
        ordering = ['plan', 'sequence']

    def __str__(self):
        return f"InspectionItem #{self.sequence}: {self.description[:40]}"


class TestPlan(models.Model):
    """Planned test regime for a scope target."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='test_plans')
    quality_plan = models.ForeignKey(
        QualityPlan, null=True, blank=True, on_delete=models.SET_NULL, related_name='test_plans'
    )
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='test_plans'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    title = models.CharField(max_length=200)
    test_type = models.CharField(choices=TEST_TYPE_CHOICES, max_length=15, default='field')
    environment = models.CharField(max_length=200, null=True, blank=True)
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_test_plans'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_test_plans'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Test Plan"
        verbose_name_plural = "Test Plans"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'test_type'])]

    def __str__(self):
        return f"TestPlan: {self.title} [{self.test_type}]"


class TestCase(models.Model):
    """A test case within a test plan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    test_plan = models.ForeignKey(TestPlan, on_delete=models.CASCADE, related_name='cases')
    code = models.CharField(max_length=50)
    title = models.CharField(max_length=200)
    preconditions = models.TextField(null=True, blank=True)
    steps = models.TextField(null=True, blank=True)
    expected_result = models.TextField(null=True, blank=True)
    acceptance_criterion = models.ForeignKey(
        AcceptanceCriterion, null=True, blank=True, on_delete=models.SET_NULL, related_name='test_cases'
    )
    priority = models.CharField(choices=PRIORITY_CHOICES, max_length=10, default='medium')
    sequence = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Test Case"
        verbose_name_plural = "Test Cases"
        ordering = ['test_plan', 'sequence']

    def __str__(self):
        return f"TestCase {self.code}: {self.title[:40]}"


class Inspection(models.Model):
    """
    An executed inspection (the result of running an InspectionPlan). Links to the
    inventory material QC via ``linked_qc_ref`` (the QCInspection UUID — a loose
    reference, NOT an FK; mirrors ``BudgetActualLink.actual_reference_id``).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='inspections')
    inspection_plan = models.ForeignKey(
        InspectionPlan, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspections'
    )
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='inspections'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    inspector = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='performed_inspections'
    )
    inspection_date = models.DateField(null=True, blank=True)
    result = models.CharField(choices=INSPECTION_RESULT_CHOICES, max_length=22, default='accepted')
    score = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True
    )
    linked_qc_ref = models.CharField(
        max_length=64, null=True, blank=True,
        help_text="inventory_management QCInspection UUID (loose reference, not an FK)"
    )
    remarks = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_inspections'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Inspection"
        verbose_name_plural = "Inspections"
        ordering = ['-inspection_date', '-created_at']
        indexes = [
            models.Index(fields=['company', 'result']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"Inspection [{self.result}] on {self.inspection_date}"


class Checklist(models.Model):
    """A reusable QA/QC checklist template (fills the inventory QCTemplate gap, project-scoped)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='checklists')
    name = models.CharField(max_length=200)
    checklist_kind = models.CharField(choices=CHECKLIST_KIND_CHOICES, max_length=4, default='qc')
    category = models.CharField(max_length=120, null=True, blank=True)
    is_template = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_checklists'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Checklist"
        verbose_name_plural = "Checklists"
        ordering = ['company', 'name']
        indexes = [models.Index(fields=['company', 'checklist_kind'])]

    def __str__(self):
        return f"Checklist[{self.checklist_kind}]: {self.name}"


class ChecklistItem(models.Model):
    """A question/line within a checklist."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='items')
    text = models.CharField(max_length=300)
    response_type = models.CharField(choices=CHECKLIST_RESPONSE_TYPE_CHOICES, max_length=10, default='pass_fail')
    expected = models.CharField(max_length=120, null=True, blank=True)
    weight = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=1
    )
    sequence = models.PositiveIntegerField(default=0)
    mandatory = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Checklist Item"
        verbose_name_plural = "Checklist Items"
        ordering = ['checklist', 'sequence']

    def __str__(self):
        return f"ChecklistItem #{self.sequence}: {self.text[:40]}"


class ChecklistRun(models.Model):
    """An execution of a checklist against a scope target."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='checklist_runs')
    checklist = models.ForeignKey(Checklist, on_delete=models.PROTECT, related_name='runs')
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='checklist_runs'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    run_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='checklist_runs'
    )
    run_at = models.DateTimeField(auto_now_add=True)
    result = models.CharField(choices=CHECKLIST_RUN_RESULT_CHOICES, max_length=12, default='pass')
    score = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True
    )
    notes = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = "Checklist Run"
        verbose_name_plural = "Checklist Runs"
        ordering = ['-run_at']
        indexes = [
            models.Index(fields=['company', 'result']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"ChecklistRun [{self.result}] of {self.checklist_id} @ {self.run_at}"


class ChecklistResult(models.Model):
    """A per-item answer captured in a checklist run."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(ChecklistRun, on_delete=models.CASCADE, related_name='results')
    item = models.ForeignKey(ChecklistItem, on_delete=models.PROTECT, related_name='results')
    response = models.CharField(max_length=255, null=True, blank=True)
    passed = models.BooleanField(default=True)
    comment = models.TextField(null=True, blank=True)
    evidence_ref = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        verbose_name = "Checklist Result"
        verbose_name_plural = "Checklist Results"
        ordering = ['run', 'item__sequence']

    def __str__(self):
        return f"ChecklistResult {'PASS' if self.passed else 'FAIL'} for item {self.item_id}"


class NonConformanceReport(models.Model):
    """
    A formal non-conformance. Its disposition is approved through the generic
    signatory engine, and (for rework/repair) drives a CAPA; closure is also
    signatory-gated. Carries the signatory contract (get_notification_id /
    get_approval_version → self, not versioned).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='ncrs')
    ncr_ref = models.CharField(max_length=50, help_text="Auto NCR-#### per company")

    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='ncrs'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    standard = models.ForeignKey(
        QualityStandard, null=True, blank=True, on_delete=models.SET_NULL, related_name='ncrs'
    )
    severity = models.CharField(choices=DEFECT_SEVERITY_CHOICES, max_length=10, default='major')
    description = models.TextField()
    nonconformity_detail = models.TextField(null=True, blank=True)
    disposition = models.CharField(choices=NCR_DISPOSITION_CHOICES, max_length=12, null=True, blank=True)
    status = models.CharField(choices=NCR_STATUS_CHOICES, max_length=22, default='open')

    raised_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='raised_ncrs'
    )
    rca = models.ForeignKey(
        RootCauseAnalysis, null=True, blank=True, on_delete=models.SET_NULL, related_name='ncrs'
    )
    linked_defect = models.ForeignKey(
        Defect, null=True, blank=True, on_delete=models.SET_NULL, related_name='ncrs'
    )
    cost_of_nonconformance = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_ncrs'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='closed_ncrs'
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Non-Conformance Report"
        verbose_name_plural = "Non-Conformance Reports"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"NCR {self.ncr_ref} [{self.status}]"

    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """NCR is not versioned — it is its own approval task."""
        return self


class CorrectivePreventiveAction(models.Model):
    """A corrective or preventive action (CAPA) sourced from an NCR / Defect / Risk / AuditFinding."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='capas')
    capa_ref = models.CharField(max_length=50, help_text="Auto CAPA-#### per company")
    action_kind = models.CharField(choices=CAPA_KIND_CHOICES, max_length=12, default='corrective')

    # Source entity (NCR / Defect / Risk / AuditFinding) via GenericFK.
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='capas'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    source_object = GenericForeignKey('content_type', 'object_id')

    description = models.TextField()
    root_cause_ref = models.ForeignKey(
        RootCauseAnalysis, null=True, blank=True, on_delete=models.SET_NULL, related_name='capas'
    )
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_capas'
    )
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=CAPA_STATUS_CHOICES, max_length=12, default='planned')
    effectiveness_check = models.TextField(null=True, blank=True)
    effectiveness_result = models.CharField(choices=CAPA_EFFECTIVENESS_CHOICES, max_length=12, default='pending')
    verified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='verified_capas'
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_capas'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Corrective/Preventive Action"
        verbose_name_plural = "Corrective/Preventive Actions"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"CAPA {self.capa_ref} [{self.action_kind}/{self.status}]"


class AuditFinding(models.Model):
    """A quality-audit finding. Major findings route their action through the signatory engine."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='audit_findings')
    finding_ref = models.CharField(max_length=50, help_text="Auto AF-#### per company")

    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_findings'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    audit_title = models.CharField(max_length=200)
    finding = models.TextField()
    finding_type = models.CharField(choices=AUDIT_FINDING_TYPE_CHOICES, max_length=12, default='observation')
    standard = models.ForeignKey(
        QualityStandard, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_findings'
    )
    status = models.CharField(choices=AUDIT_FINDING_STATUS_CHOICES, max_length=12, default='open')
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_audit_findings'
    )
    linked_capa = models.ForeignKey(
        CorrectivePreventiveAction, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_findings'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_audit_findings'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Audit Finding"
        verbose_name_plural = "Audit Findings"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['finding_type']),
        ]

    def __str__(self):
        return f"AuditFinding {self.finding_ref} [{self.finding_type}/{self.status}]"

    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """AuditFinding is not versioned — it is its own approval task."""
        return self


class QualityKPISnapshot(models.Model):
    """
    Materialised quality KPIs (read model) for a company / project at a point in
    time. Computed by ``engine_core.quality.kpis`` (Celery or on-demand). Blends
    project-level executions with material QC rolled up by project from
    ``inventory_management.quality_control`` (read-only).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='quality_kpi_snapshots')
    project = models.ForeignKey(
        Project, null=True, blank=True, on_delete=models.CASCADE, related_name='quality_kpi_snapshots',
        help_text="Null = company-wide snapshot"
    )
    as_of_date = models.DateField()

    open_defects = models.PositiveIntegerField(default=0)
    critical_defects = models.PositiveIntegerField(default=0)
    ncr_count = models.PositiveIntegerField(default=0)
    defect_density = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    ncr_closure_rate = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    capa_closure_rate = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    first_pass_yield = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    rework_pct = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    inspection_pass_rate = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    cost_of_nonconformance = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Quality KPI Snapshot"
        verbose_name_plural = "Quality KPI Snapshots"
        ordering = ['-as_of_date']
        unique_together = [['company', 'project', 'as_of_date']]
        indexes = [models.Index(fields=['company', 'as_of_date'])]

    def __str__(self):
        return f"QualityKPISnapshot {self.company_id}/{self.project_id} @ {self.as_of_date}"
