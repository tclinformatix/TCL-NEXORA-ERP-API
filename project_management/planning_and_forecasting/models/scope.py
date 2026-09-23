import uuid
from django.db import models
from snapshot.models import EmployeeModelSnapshot
from project_management.models import Project, ProjectWorks
from system_manager.utils.model_utils import ModelSettings
import re

class ScopeBaseline(models.Model):
    """
    A versioned, approvable, freezable snapshot of a project's scope statement.
    Exactly one baseline is `is_current` per project. Approval is routed through
    the generic Signatory Engine (this model is a signatory *task*).
    """

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('frozen', 'Frozen'),
        ('superseded', 'Superseded'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='scope_baselines')
    version_no = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='draft')
    is_current = models.BooleanField(default=False)
    parent_version = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='revisions'
    )

    frozen_at = models.DateTimeField(null=True, blank=True)
    frozen_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='frozen_scope_baselines'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_scope_baselines'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_scope_baselines'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Scope Baseline"
        verbose_name_plural = "Scope Baselines"
        ordering = ['project', '-version_no']
        unique_together = [['project', 'version_no']]
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['project', 'is_current']),
        ]

    def __str__(self):
        return f"Scope v{self.version_no}: {self.title} | {self.project.project_name} ({self.status})"

    # ---- Signatory Engine contract ----
    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """Return the version that holds the active approvals for this baseline."""
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        content_type = ContentType.objects.get_for_model(self)
        if ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(self.pk)
        ).exists():
            return self
        for version in ScopeBaseline.objects.filter(project=self.project).order_by('-version_no'):
            if version.pk == self.pk:
                continue
            if ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(version.pk)
            ).exists():
                return version
        return self


class Deliverable(models.Model):
    """A tangible output owned by a scope baseline."""

    DELIVERABLE_TYPE_CHOICES = (
        ('product', 'Product'),
        ('document', 'Document'),
        ('service', 'Service'),
        ('milestone', 'Milestone'),
    )

    STATUS_CHOICES = (
        ('planned', 'Planned'),
        ('in_progress', 'In Progress'),
        ('delivered', 'Delivered'),
        ('accepted', 'Accepted'),
        ('rejected', 'Rejected'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_baseline = models.ForeignKey(ScopeBaseline, on_delete=models.CASCADE, related_name='deliverables')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='deliverables')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50)
    description = models.TextField(null=True, blank=True)
    acceptance_criteria = models.TextField(null=True, blank=True)
    deliverable_type = models.CharField(choices=DELIVERABLE_TYPE_CHOICES, max_length=15, default='product')
    due_date = models.DateField(null=True, blank=True)
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_deliverables'
    )
    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='planned')
    sort_order = models.PositiveIntegerField(default=0)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_deliverables'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Deliverable"
        verbose_name_plural = "Deliverables"
        ordering = ['scope_baseline', 'sort_order']
        unique_together = [['scope_baseline', 'code']]

    def __str__(self):
        return f"Deliverable: {self.name} ({self.code}) | {self.status}"

    def _generate_code(self):
        project_code = self.project.project_code[:3].upper()
        prefix = f"{project_code}-{self.deliverable_type[:3].upper()}-DLV-"

        last = (
            Deliverable.objects.filter(
                scope_baseline=self.scope_baseline,
                deliverable_type=self.deliverable_type,
                code__startswith=prefix,
            )
            .order_by("-code")
            .first()
        )

        if last:
            match = re.search(r"(\d+)$", last.code)
            last_number = int(match.group(1)) if match else 0
        else:
            last_number = 0

        return f"{prefix}{last_number + 1:04d}"

    def save(self, *args, **kwargs):
        # Only ever mint a code for a deliverable that has none. This used to run
        # unconditionally, which discarded the code the create form asks the user
        # for and re-minted a NEW code on every update — so editing a deliverable
        # silently renamed it and stranded anything referencing the old code.
        if not self.code:
            self.code = self._generate_code()
        super().save(*args, **kwargs)


class ScopeItem(models.Model):
    """An atomic in/out-of-scope statement; the leaf of scope (may map to WBS)."""

    INCLUSION_CHOICES = (
        ('in_scope', 'In Scope'),
        ('out_of_scope', 'Out of Scope'),
        ('assumption', 'Assumption'),
        ('exclusion', 'Exclusion'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_baseline = models.ForeignKey(ScopeBaseline, on_delete=models.CASCADE, related_name='scope_items')
    deliverable = models.ForeignKey(
        Deliverable, null=True, blank=True, on_delete=models.SET_NULL, related_name='scope_items'
    )
    parent_item = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='children'
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)
    inclusion = models.CharField(choices=INCLUSION_CHOICES, max_length=15, default='in_scope')
    project_work = models.ForeignKey(
        ProjectWorks, null=True, blank=True, on_delete=models.SET_NULL, related_name='scope_items'
    )
    estimated_effort_hours = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True
    )
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Scope Item"
        verbose_name_plural = "Scope Items"
        ordering = ['scope_baseline', 'sort_order']
        indexes = [
            models.Index(fields=['scope_baseline', 'inclusion']),
        ]

    def __str__(self):
        return f"ScopeItem: {self.name} ({self.code}) [{self.inclusion}]"


class ScopeChangeRequest(models.Model):
    """
    Change-request workflow against a (usually frozen) scope baseline.
    Approval routed through the Signatory Engine; on approval a new baseline
    revision is materialised and made current.
    """

    CHANGE_TYPE_CHOICES = (
        ('addition', 'Addition'),
        ('removal', 'Removal'),
        ('modification', 'Modification'),
    )

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('under_review', 'Under Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('implemented', 'Implemented'),
        ('cancelled', 'Cancelled'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='scope_change_requests')
    scope_baseline = models.ForeignKey(ScopeBaseline, on_delete=models.PROTECT, related_name='change_requests')
    cr_number = models.CharField(max_length=60, help_text="Auto-generated CR-{project}-{seq}")
    title = models.CharField(max_length=200)
    description = models.TextField(null=True, blank=True)
    justification = models.TextField(null=True, blank=True)
    change_type = models.CharField(choices=CHANGE_TYPE_CHOICES, max_length=15, default='modification')

    impact_scope = models.TextField(null=True, blank=True)
    impact_schedule_days = models.IntegerField(default=0)
    impact_cost = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0
    )

    status = models.CharField(choices=STATUS_CHOICES, max_length=15, default='draft')
    requested_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='requested_scope_crs'
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='decided_scope_crs'
    )
    resulting_baseline = models.ForeignKey(
        ScopeBaseline, null=True, blank=True, on_delete=models.SET_NULL, related_name='originating_change_requests'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Scope Change Request"
        verbose_name_plural = "Scope Change Requests"
        ordering = ['-created_at']
        unique_together = [['project', 'cr_number']]
        indexes = [
            models.Index(fields=['project', 'status']),
        ]

    def __str__(self):
        return f"CR {self.cr_number}: {self.title} | {self.status}"

    def get_notification_id(self):
        return self.pk


class ScopeChangeLine(models.Model):
    """A concrete item-level change proposed by a ScopeChangeRequest."""

    ACTION_CHOICES = (
        ('add', 'Add'),
        ('remove', 'Remove'),
        ('modify', 'Modify'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    change_request = models.ForeignKey(ScopeChangeRequest, on_delete=models.CASCADE, related_name='lines')
    action = models.CharField(choices=ACTION_CHOICES, max_length=10, default='modify')
    target_scope_item = models.ForeignKey(
        ScopeItem, null=True, blank=True, on_delete=models.SET_NULL, related_name='change_lines'
    )
    proposed_payload = models.JSONField(default=dict, blank=True)
    applied = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Scope Change Line"
        verbose_name_plural = "Scope Change Lines"
        ordering = ['change_request', 'created_at']

    def __str__(self):
        return f"{self.change_request.cr_number} | {self.action} | applied={self.applied}"
