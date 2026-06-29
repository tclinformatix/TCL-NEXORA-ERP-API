"""
Planning & Forecasting — Phase 11 construction contract administration.

The client-facing main contract and its payment/contractual milestones. The contract
carries the commercial terms (value, retention, mobilization advance, escalation, DLP)
that drive client billing (IPC) and contract finance. Approvable through the generic
signatory engine (draft → submitted → active).

    Project 1─* Contract 1─* ContractMilestone
    Contract ─link→ Phase 1 Milestone (payment/contractual milestones)
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project


class Contract(models.Model):
    """The client-facing main contract for a construction/EPC project."""

    CONTRACT_TYPE_CHOICES = (
        ('lump_sum', 'Lump Sum'),
        ('item_rate', 'Item Rate (BOQ-measured)'),
        ('cost_plus', 'Cost Plus'),
        ('epc', 'EPC / Turnkey'),
        ('percentage_rate', 'Percentage Rate'),
    )
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted for Approval'),
        ('active', 'Active'),
        ('on_hold', 'On Hold'),
        ('completed', 'Completed'),
        ('closed', 'Closed'),
        ('terminated', 'Terminated'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='contracts')
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='contracts')

    contract_no = models.CharField(max_length=60)
    title = models.CharField(max_length=200)
    client_name = models.CharField(max_length=200, null=True, blank=True, help_text="External client party")
    client_ref = models.CharField(max_length=120, null=True, blank=True, help_text="Client's own contract reference")

    contract_type = models.CharField(choices=CONTRACT_TYPE_CHOICES, max_length=20, default='item_rate')
    contract_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                         help_text="Current contract value in base currency (revised by approved VOs)")
    original_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                         help_text="Award value before any variation (set on first approval)")
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='contracts',
        help_text="Contract currency (defaults to company base)",
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT, related_name='contracts',
        help_text="Cost/profit center the IPC revenue & AR post against (GL analysis dimension)",
    )

    # ── Contract finance terms ───────────────────────────────────────────────
    retention_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                        help_text="% withheld from each client bill (IPC)")
    retention_cap_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                            help_text="Max cumulative retention as % of contract value")
    mobilization_advance_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                                   help_text="Mobilization advance as % of contract value")
    advance_recovery_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                               help_text="% of each IPC applied to recover the advance")
    has_escalation = models.BooleanField(default=False, help_text="Price escalation clause present")
    escalation_formula = models.JSONField(null=True, blank=True,
                                          help_text="Cost-index formula: indices + weights")
    defect_liability_days = models.PositiveIntegerField(default=0,
                                                        help_text="DLP days before final retention release")

    start_date = models.DateField(null=True, blank=True)
    completion_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')

    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_contracts'
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_contracts'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Contract"
        verbose_name_plural = "Contracts"
        ordering = ['-created_at']
        unique_together = [['company', 'contract_no']]
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['company']),
        ]

    def __str__(self):
        return f"Contract {self.contract_no} — {self.title} ({self.status})"

    # ---- Signatory Engine contract ----
    def get_notification_id(self):
        return self.pk


class ContractMilestone(models.Model):
    """A payment / contractual milestone on a contract; may link a Phase 1 Milestone."""

    TRIGGER_CHOICES = (
        ('date', 'Date'),
        ('physical_pct', 'Physical % Complete'),
        ('deliverable', 'Deliverable'),
        ('manual', 'Manual'),
    )
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('achieved', 'Achieved'),
        ('certified', 'Certified'),
        ('paid', 'Paid'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='milestones')
    milestone = models.ForeignKey(
        'planning_and_forecasting.Milestone', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='contract_milestones',
    )
    name = models.CharField(max_length=200)
    milestone_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                          help_text="Payment value tied to this milestone (base currency)")
    trigger = models.CharField(choices=TRIGGER_CHOICES, max_length=15, default='manual')
    target_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                     help_text="Physical % that triggers this milestone (when trigger=physical_pct)")
    target_date = models.DateField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='pending')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Contract Milestone"
        verbose_name_plural = "Contract Milestones"
        ordering = ['contract', 'target_date']
        indexes = [
            models.Index(fields=['contract', 'status']),
        ]

    def __str__(self):
        return f"Milestone {self.name} ({self.status}) — {self.milestone_value}"
