from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# What get_main_status() returns for an HRM task, and so what
# ERPSignatoryApproval.approve/reject (system_manager.signatory_layer.models) check before
# letting a signatory act.
#
# ERP writes pending/approved/rejected itself as the chain moves. HRM pushes the rest —
# the statuses only it can know, meaning money has moved or the record is closed (paid,
# disbursed, completed, cancelled) — via upsert_hrm_task with status_only. Those are
# absent from both allowed lists, which is what stops a signatory approving a payroll
# run that has already been paid.
TASK_STATUS_CHOICES = (
    ('draft', 'Draft'),
    ('pending', 'Pending'),
    ('pending_approval', 'Pending Approval'),
    ('submitted', 'Submitted'),
    ('resubmitted', 'Resubmitted'),
    ('under_review', 'Under Review'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('cancelled', 'Cancelled'),
    ('calculated','Calculated'),
    ('paid', 'Paid'),
    ('disbursed', 'Disbursed'),
    ('completed', 'Completed'),
)


class HRMTaskType(models.Model):
    """
    Registry of HRM model types that can be routed through the ERP signatory
    engine. Adding a new HRM workflow to the signatory system is a matter of
    creating one row here (key + label) — never a new ERP model or migration.

    ``key`` is the stable identifier HRM sends on every push/action call
    (e.g. "salary_advance"); ``label`` is what admins configuring an
    ERPSignatoryEngine see in the picker.
    """

    key = models.SlugField(max_length=100, unique=True)
    label = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'HRM Task Type'
        verbose_name_plural = 'HRM Task Types'
        ordering = ['label']

    def __str__(self):
        return self.label


class HRMTaskSnapshot(models.Model):
    """
    Generic local stand-in for an HRM record that needs signatory approvals.

    One shared ContentType (this model) covers every HRM task type — which
    concrete workflow a row belongs to is carried by ``task_type``, not by a
    dedicated ERP model/migration per workflow. ``ERPSignatoryEngine`` /
    ``ERPSignatoryApproval`` operate on this row exactly like any ERP-native
    task model: ``task_object_id`` is this row's own pk (a UUID string),
    letting ``ContentType.objects.get_for_model(HRMTaskSnapshot)`` /
    ``GenericForeignKey`` work unmodified.

    ``hrm_object_id`` is the id of the real record back in HRM — that's the
    identifier used on every call/webhook between the two services.
    """

    task_type = models.ForeignKey(
        HRMTaskType,
        on_delete=models.PROTECT,
        related_name='snapshots',
    )
    hrm_object_id = models.CharField(max_length=64)

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.PROTECT,
        related_name='hrm_task_snapshots',
    )
    submitter = models.ForeignKey(
        EmployeeModelSnapshot,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='submitted_hrm_task_snapshots',
    )

    # HRM's own status for this record, kept current via the same real-time
    # push signal as the other snapshots. get_main_status() for HRM task types
    # reads this field directly — no callback into HRM needed on the approve/
    # reject hot path.
    status = models.CharField(max_length=30, choices=TASK_STATUS_CHOICES, default='draft')

    # Free-form data the signatory UI wants to display (amount, reason, dates,
    # whatever the specific task_type cares about) without needing its own
    # dedicated ERP model.
    payload = models.JSONField(default=dict, blank=True)

    last_synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'HRM Task Snapshot'
        verbose_name_plural = 'HRM Task Snapshots'
        unique_together = ['task_type', 'hrm_object_id']
        indexes = [
            models.Index(fields=['task_type', 'hrm_object_id']),
            models.Index(fields=['company']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.task_type.key}:{self.hrm_object_id} ({self.status})"
