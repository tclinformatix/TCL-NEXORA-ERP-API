"""
Planning & Forecasting — Phase 6 Stakeholder Management models (Part 1: register).

Stakeholder governance: who has a stake in a portfolio/program/project, their
influence × interest (which derives an engagement ``quadrant``), the current vs
desired engagement level (the gap surfaces on dashboards), and sentiment.

People are referenced only through ``EmployeeModelSnapshot`` (internal stakeholders);
external stakeholders carry plain contact fields and never get an ERP login.
Communication plans, meetings, decision logs, document review, comments/mentions/
notifications and escalation arrive in later parts (Parts 2-5) in this same module file.

Design rule (SDD): planning stores its own data + references; the influence×interest
``quadrant`` is *derived* by the pure ``engine_core.stakeholder.matrix`` functions.
"""

import uuid

from django.db import models
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from .risk import _ScopedPlanningItem


# ---- shared choices ---------------------------------------------------------
STAKEHOLDER_LEVEL_CHOICES = (
    ('portfolio', 'Portfolio'),
    ('program', 'Program'),
    ('project', 'Project'),
)

STAKEHOLDER_KIND_CHOICES = (
    ('internal', 'Internal'),
    ('external', 'External'),
)

STAKEHOLDER_ROLE_CHOICES = (
    ('sponsor', 'Sponsor'),
    ('client', 'Client'),
    ('end_user', 'End User'),
    ('regulator', 'Regulator'),
    ('supplier', 'Supplier'),
    ('team', 'Team'),
    ('pmo', 'PMO'),
    ('executive', 'Executive'),
    ('other', 'Other'),
)

INFLUENCE_INTEREST_CHOICES = (
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
)

QUADRANT_CHOICES = (
    ('manage_closely', 'Manage Closely'),
    ('keep_satisfied', 'Keep Satisfied'),
    ('keep_informed', 'Keep Informed'),
    ('monitor', 'Monitor'),
)

ENGAGEMENT_CHOICES = (
    ('unaware', 'Unaware'),
    ('resistant', 'Resistant'),
    ('neutral', 'Neutral'),
    ('supportive', 'Supportive'),
    ('leading', 'Leading'),
)

SENTIMENT_CHOICES = (
    ('positive', 'Positive'),
    ('neutral', 'Neutral'),
    ('negative', 'Negative'),
)


class Stakeholder(models.Model):
    """
    A stakeholder register row, scoped to portfolio/program/project (one scope FK
    set per ``level``). ``quadrant`` is derived from influence × interest by the
    pure ``engine_core.stakeholder.matrix.derive_quadrant`` and recomputed whenever
    influence or interest change.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='stakeholders')

    level = models.CharField(choices=STAKEHOLDER_LEVEL_CHOICES, max_length=10, default='project')
    portfolio = models.ForeignKey(
        'planning_and_forecasting.Portfolio', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='stakeholders'
    )
    program = models.ForeignKey(
        'planning_and_forecasting.Program', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='stakeholders'
    )
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='stakeholders')

    stakeholder_kind = models.CharField(choices=STAKEHOLDER_KIND_CHOICES, max_length=10, default='internal')
    employee = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='stakeholder_roles',
        help_text="Set for internal stakeholders"
    )
    external_name = models.CharField(max_length=255, null=True, blank=True)
    external_org = models.CharField(max_length=255, null=True, blank=True)
    external_email = models.EmailField(null=True, blank=True)
    external_phone = models.CharField(max_length=50, null=True, blank=True)

    role = models.CharField(choices=STAKEHOLDER_ROLE_CHOICES, max_length=12, default='other')
    influence = models.CharField(choices=INFLUENCE_INTEREST_CHOICES, max_length=10, default='low')
    interest = models.CharField(choices=INFLUENCE_INTEREST_CHOICES, max_length=10, default='low')
    quadrant = models.CharField(choices=QUADRANT_CHOICES, max_length=15, default='monitor',
                                help_text="Derived from influence × interest")

    engagement_current = models.CharField(choices=ENGAGEMENT_CHOICES, max_length=12, default='neutral')
    engagement_desired = models.CharField(choices=ENGAGEMENT_CHOICES, max_length=12, default='supportive')
    sentiment = models.CharField(choices=SENTIMENT_CHOICES, max_length=10, default='neutral')

    notes = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_stakeholders'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Stakeholder"
        verbose_name_plural = "Stakeholders"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'quadrant']),
            models.Index(fields=['project', 'quadrant']),
            models.Index(fields=['level']),
        ]

    def __str__(self):
        who = self.employee.employee_full_name if self.employee_id else (self.external_name or 'Unnamed')
        return f"Stakeholder: {who} ({self.role}/{self.quadrant})"

    @property
    def display_name(self):
        if self.employee_id:
            return self.employee.employee_full_name
        return self.external_name or self.external_org or 'Unnamed'


# ===================================================================
# Part 2 — Generic engagement backbone: Comment / Mention / Notification
# Built generically (GenericForeignKey) so ANY planning entity (this phase's or
# another phase's) can be commented on, @mentioned, and notified about. Exposed
# module-wide as the `pf/comments`, `pf/mentions`, `pf/notifications` services.
# ===================================================================

NOTIFICATION_CATEGORY_CHOICES = (
    ('mention', 'Mention'),
    ('approval', 'Approval'),
    ('escalation', 'Escalation'),
    ('meeting', 'Meeting'),
    ('comm_activity', 'Communication Activity'),
    ('risk', 'Risk'),
    ('milestone', 'Milestone'),
    ('system', 'System'),
)

NOTIFICATION_CHANNEL_CHOICES = (
    ('in_app', 'In-App'),
    ('email', 'Email'),
    ('hrm', 'HRM'),
)

NOTIFICATION_STATUS_CHOICES = (
    ('queued', 'Queued'),
    ('sent', 'Sent'),
    ('failed', 'Failed'),
    ('read', 'Read'),
)


class Comment(models.Model):
    """
    A threaded comment attached to any planning entity via a GenericForeignKey.
    ``object_id`` is a CharField because planning PKs are UUID/char. Replies point
    at a ``parent_comment`` (same entity) to form threads.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='pf_comments')
    object_id = models.CharField(max_length=64)
    content_object = GenericForeignKey('content_type', 'object_id')

    author = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='authored_comments'
    )
    body = models.TextField()
    parent_comment = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='replies')
    is_edited = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Comment"
        verbose_name_plural = "Comments"
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"Comment by {self.author_id or 'unknown'} on {self.content_type}:{self.object_id}"


class Mention(models.Model):
    """
    An @mention of an employee, raised from a comment (``comment`` FK) and pointing
    at the source entity via a GenericForeignKey. Drives a ``Notification`` to the
    mentioned employee.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    comment = models.ForeignKey(Comment, null=True, blank=True, on_delete=models.CASCADE, related_name='mentions')
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='pf_mentions')
    object_id = models.CharField(max_length=64)
    content_object = GenericForeignKey('content_type', 'object_id')

    mentioned_employee = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.CASCADE, related_name='mentions_received'
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='mentions_made'
    )
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Mention"
        verbose_name_plural = "Mentions"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['mentioned_employee', 'is_read']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"Mention of {self.mentioned_employee_id} ({'read' if self.is_read else 'unread'})"


class Notification(models.Model):
    """
    The ERP-side notification ledger. Every notification (mention, approval,
    escalation, meeting, communication activity, …) is persisted here regardless of
    delivery success; actual delivery goes through HRM
    (``sync_provider/send-notification/``). A GenericForeignKey carries the deep-link
    target so the frontend can resolve the entity.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient_employee = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.CASCADE, related_name='planning_notifications'
    )
    title = models.CharField(max_length=255)
    body = models.TextField(null=True, blank=True)
    category = models.CharField(choices=NOTIFICATION_CATEGORY_CHOICES, max_length=15, default='system')

    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name='pf_notifications'
    )
    object_id = models.CharField(max_length=64, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    link = models.CharField(max_length=500, null=True, blank=True)
    channel = models.CharField(choices=NOTIFICATION_CHANNEL_CHOICES, max_length=10, default='hrm')
    status = models.CharField(choices=NOTIFICATION_STATUS_CHOICES, max_length=10, default='queued')
    sent_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['recipient_employee', 'status']),
            models.Index(fields=['category']),
        ]

    def __str__(self):
        return f"Notification[{self.category}] to {self.recipient_employee_id} ({self.status})"


# ===================================================================
# Part 3 — Communication plan & activities (scheduled stakeholder comms)
# ===================================================================

COMM_CHANNEL_CHOICES = (
    ('email', 'Email'),
    ('meeting', 'Meeting'),
    ('report', 'Report'),
    ('dashboard', 'Dashboard'),
    ('portal', 'Portal'),
    ('call', 'Call'),
)

COMM_FREQUENCY_CHOICES = (
    ('once', 'Once'),
    ('daily', 'Daily'),
    ('weekly', 'Weekly'),
    ('biweekly', 'Bi-weekly'),
    ('monthly', 'Monthly'),
    ('milestone', 'Milestone'),
)

COMM_ACTIVITY_STATUS_CHOICES = (
    ('planned', 'Planned'),
    ('active', 'Active'),
    ('paused', 'Paused'),
    ('done', 'Done'),
)


class CommunicationPlan(_ScopedPlanningItem):
    """
    A stakeholder communication plan scoped to a portfolio/program/project (reuses
    the shared ``_ScopedPlanningItem`` abstract). Owns a set of recurring
    ``CommunicationActivity`` rows that drive scheduled notifications.
    """

    name = models.CharField(max_length=200)
    objective = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = "Communication Plan"
        verbose_name_plural = "Communication Plans"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company']),
        ]

    def __str__(self):
        return f"CommunicationPlan: {self.name}"


class CommunicationActivity(models.Model):
    """
    A planned communication within a plan — who (audience stakeholders), how
    (channel), how often (frequency), and when next (``next_due_date``). Recurring
    activities drive Celery-dispatched notifications; ``next_due_date`` advances on
    each dispatch.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(CommunicationPlan, on_delete=models.CASCADE, related_name='activities')
    title = models.CharField(max_length=200)
    audience = models.ManyToManyField(Stakeholder, blank=True, related_name='communication_activities')
    channel = models.CharField(choices=COMM_CHANNEL_CHOICES, max_length=12, default='email')
    frequency = models.CharField(choices=COMM_FREQUENCY_CHOICES, max_length=12, default='weekly')
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='owned_communication_activities'
    )
    format = models.CharField(max_length=120, null=True, blank=True, help_text="e.g. PDF status deck, 1-pager")
    next_due_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=COMM_ACTIVITY_STATUS_CHOICES, max_length=10, default='planned')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='created_communication_activities'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Communication Activity"
        verbose_name_plural = "Communication Activities"
        ordering = ['plan', 'title']
        indexes = [
            models.Index(fields=['plan', 'status']),
            models.Index(fields=['status', 'next_due_date']),
        ]

    def __str__(self):
        return f"CommunicationActivity: {self.title} ({self.frequency}/{self.status})"


# ===================================================================
# Part 4 — Meetings, attendees, action items & decision log
# ===================================================================

MEETING_TYPE_CHOICES = (
    ('kickoff', 'Kickoff'),
    ('status', 'Status'),
    ('review', 'Review'),
    ('steering', 'Steering'),
    ('retrospective', 'Retrospective'),
    ('adhoc', 'Ad-hoc'),
)

MEETING_STATUS_CHOICES = (
    ('scheduled', 'Scheduled'),
    ('held', 'Held'),
    ('cancelled', 'Cancelled'),
)

ATTENDANCE_CHOICES = (
    ('invited', 'Invited'),
    ('attended', 'Attended'),
    ('absent', 'Absent'),
    ('excused', 'Excused'),
)

ACTION_ITEM_STATUS_CHOICES = (
    ('open', 'Open'),
    ('in_progress', 'In Progress'),
    ('done', 'Done'),
    ('overdue', 'Overdue'),
)

DECISION_TYPE_CHOICES = (
    ('scope', 'Scope'),
    ('schedule', 'Schedule'),
    ('budget', 'Budget'),
    ('resource', 'Resource'),
    ('risk', 'Risk'),
    ('technical', 'Technical'),
    ('other', 'Other'),
)

DECISION_STATUS_CHOICES = (
    ('proposed', 'Proposed'),
    ('pending','Pending'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('deferred', 'Deferred'),
    ('superseded', 'Superseded'),
)


class Meeting(_ScopedPlanningItem):
    """A project/program/portfolio meeting with agenda, minutes, attendees and action items."""

    title = models.CharField(max_length=255)
    meeting_type = models.CharField(choices=MEETING_TYPE_CHOICES, max_length=14, default='status')
    scheduled_at = models.DateTimeField(null=True, blank=True)
    duration_min = models.PositiveIntegerField(null=True, blank=True)
    location = models.CharField(max_length=255, null=True, blank=True)
    link = models.CharField(max_length=500, null=True, blank=True, help_text="Video-call / meeting link")
    organizer = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='organized_meetings'
    )
    agenda = models.TextField(null=True, blank=True)
    minutes = models.TextField(null=True, blank=True)
    status = models.CharField(choices=MEETING_STATUS_CHOICES, max_length=10, default='scheduled')

    class Meta:
        verbose_name = "Meeting"
        verbose_name_plural = "Meetings"
        ordering = ['-scheduled_at', '-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'meeting_type']),
        ]

    def __str__(self):
        return f"Meeting: {self.title} ({self.meeting_type}/{self.status})"


class MeetingAttendee(models.Model):
    """An invited participant — an internal employee or a (possibly external) stakeholder."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name='attendees')
    stakeholder = models.ForeignKey(
        Stakeholder, null=True, blank=True, on_delete=models.SET_NULL, related_name='meeting_attendances'
    )
    employee = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='meeting_attendances'
    )
    attendance = models.CharField(choices=ATTENDANCE_CHOICES, max_length=10, default='invited')
    role = models.CharField(max_length=100, null=True, blank=True, help_text="Role in the meeting")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Meeting Attendee"
        verbose_name_plural = "Meeting Attendees"
        ordering = ['meeting', 'created_at']
        indexes = [
            models.Index(fields=['meeting', 'attendance']),
        ]

    def __str__(self):
        return f"Attendee ({self.attendance}) of {self.meeting_id}"


class MeetingActionItem(models.Model):
    """An action item arising from a meeting; may be linked to a risk or an issue (Phase 5)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name='action_items')
    description = models.TextField()
    owner = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='owned_action_items'
    )
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=ACTION_ITEM_STATUS_CHOICES, max_length=12, default='open')
    linked_risk = models.ForeignKey(
        'planning_and_forecasting.Risk', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='meeting_action_items'
    )
    linked_issue = models.ForeignKey(
        'planning_and_forecasting.Issue', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='meeting_action_items'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Meeting Action Item"
        verbose_name_plural = "Meeting Action Items"
        ordering = ['meeting', 'due_date']
        indexes = [
            models.Index(fields=['meeting', 'status']),
            models.Index(fields=['status', 'due_date']),
        ]

    def __str__(self):
        return f"ActionItem ({self.status}): {self.description[:40]}"


class DecisionLog(_ScopedPlanningItem):
    """
    A project decision register entry. Decisions requiring formal approval route
    through the generic Signatory Engine (hence ``get_notification_id`` /
    ``get_approval_version``). Superseding a decision links old → new.
    """

    decision_ref = models.CharField(max_length=50, help_text="Auto DEC-#### per company")
    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    rationale = models.TextField(null=True, blank=True)
    decision_type = models.CharField(choices=DECISION_TYPE_CHOICES, max_length=12, default='other')
    options_considered = models.JSONField(default=list, blank=True,
                                          help_text='[{"option": "...", "pros": "...", "cons": "..."}, ...]')
    decided_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='decisions_made'
    )
    decision_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=DECISION_STATUS_CHOICES, max_length=12, default='proposed')
    linked_meeting = models.ForeignKey(
        Meeting, null=True, blank=True, on_delete=models.SET_NULL, related_name='decisions'
    )
    superseded_by = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='supersedes'
    )
    impact = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = "Decision Log"
        verbose_name_plural = "Decision Logs"
        ordering = ['-created_at']
        unique_together = [['company', 'decision_ref']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'decision_type']),
        ]

    def __str__(self):
        return f"{self.decision_ref}: {self.title} ({self.status})"

    # ---- Signatory Engine contract ----
    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """DecisionLog is not versioned — it is its own approval task."""
        return self


# ===================================================================
# Part 5 — Document review, per-document e-signatures & escalation
# ===================================================================

DOCUMENT_REVIEW_TYPE_CHOICES = (
    ('review', 'Review'),
    ('approval', 'Approval'),
    ('sign_off', 'Sign-off'),
)

DOCUMENT_REVIEW_STATUS_CHOICES = (
    ('draft', 'Draft'),
    ('in_review', 'In Review'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('signed', 'Signed'),
)

SIGNATURE_STATUS_CHOICES = (
    ('pending', 'Pending'),
    ('signed', 'Signed'),
    ('declined', 'Declined'),
)

ESCALATION_SEVERITY_CHOICES = (
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
    ('critical', 'Critical'),
)

ESCALATION_STATUS_CHOICES = (
    ('open', 'Open'),
    ('acknowledged', 'Acknowledged'),
    ('resolved', 'Resolved'),
)


class DocumentReview(_ScopedPlanningItem):
    """
    A document review / approval / sign-off request. Multi-signer sign-off is
    managed by a per-document set of ``DocumentSignature`` rows (not the company
    signatory engine): the review becomes ``signed`` only when every signer signs,
    and ``rejected`` if any signer declines.
    """

    title = models.CharField(max_length=255)
    document_ref = models.CharField(max_length=500, help_text="File / DMS reference")
    version = models.CharField(max_length=50, default='1.0')
    review_type = models.CharField(choices=DOCUMENT_REVIEW_TYPE_CHOICES, max_length=10, default='review')
    status = models.CharField(choices=DOCUMENT_REVIEW_STATUS_CHOICES, max_length=10, default='draft')
    due_date = models.DateField(null=True, blank=True)
    initiated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='initiated_document_reviews'
    )

    class Meta:
        verbose_name = "Document Review"
        verbose_name_plural = "Document Reviews"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'review_type']),
        ]

    def __str__(self):
        return f"DocumentReview: {self.title} v{self.version} ({self.status})"


class DocumentSignature(models.Model):
    """
    One signer's signature line on a ``DocumentReview``. The integrity
    ``signature_hash`` = sha256(document_ref + version + signer + timestamp) is
    captured at signing time alongside the IP for an auditable trail.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(DocumentReview, on_delete=models.CASCADE, related_name='signatures')
    signer = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.CASCADE, related_name='document_signatures'
    )
    signature_status = models.CharField(choices=SIGNATURE_STATUS_CHOICES, max_length=10, default='pending')
    signed_at = models.DateTimeField(null=True, blank=True)
    signature_hash = models.CharField(max_length=128, null=True, blank=True, help_text="sha256 integrity hash")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    comments = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Document Signature"
        verbose_name_plural = "Document Signatures"
        ordering = ['review', 'created_at']
        unique_together = [['review', 'signer']]
        indexes = [
            models.Index(fields=['review', 'signature_status']),
        ]

    def __str__(self):
        return f"Signature[{self.signature_status}] of {self.signer_id} on {self.review_id}"


class StakeholderEscalation(_ScopedPlanningItem):
    """Escalation routing for stakeholder / communication / governance issues."""

    raised_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='raised_stakeholder_escalations'
    )
    escalated_to = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='received_stakeholder_escalations'
    )
    reason = models.TextField()
    severity = models.CharField(choices=ESCALATION_SEVERITY_CHOICES, max_length=10, default='medium')
    status = models.CharField(choices=ESCALATION_STATUS_CHOICES, max_length=12, default='open')
    linked_decision = models.ForeignKey(
        DecisionLog, null=True, blank=True, on_delete=models.SET_NULL, related_name='escalations'
    )
    linked_meeting = models.ForeignKey(
        Meeting, null=True, blank=True, on_delete=models.SET_NULL, related_name='escalations'
    )
    resolution = models.TextField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Stakeholder Escalation"
        verbose_name_plural = "Stakeholder Escalations"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['severity']),
        ]

    def __str__(self):
        return f"StakeholderEscalation ({self.severity}/{self.status})"
