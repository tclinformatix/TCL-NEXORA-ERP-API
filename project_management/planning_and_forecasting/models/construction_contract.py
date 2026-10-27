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
    # The client as a customer: its receivable (IPC) lines are tagged with this customer's
    # sub-ledger party. client_name stays as the printed name / legacy free text.
    customer = models.ForeignKey(
        'customer_management.Customer', null=True, blank=True, on_delete=models.PROTECT, related_name='contracts')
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


class VariationOrder(models.Model):
    """
    A change to contract scope/value — extends (does not replace) the Phase 1
    `ScopeChangeRequest` for BOQ/contract-value impact. On approval the signatory hook
    atomically revises `Contract.contract_value`, applies the lines to the BOQ
    (add / omit / rate-change / new-item), and marks the lines applied.
    """

    VO_TYPE_CHOICES = (
        ('addition', 'Addition'),
        ('omission', 'Omission'),
        ('rate_change', 'Rate Change'),
        ('extra_item', 'Extra Item'),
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
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='variation_orders')
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', on_delete=models.PROTECT, related_name='variation_orders',
    )
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='variation_orders')
    scope_change_request = models.ForeignKey(
        'planning_and_forecasting.ScopeChangeRequest', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='variation_orders', help_text="Phase 1 scope CR this VO implements (link, not duplicate).",
    )

    vo_no = models.CharField(max_length=60, help_text="Sequential per contract")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    justification = models.TextField(blank=True, default="")
    vo_type = models.CharField(choices=VO_TYPE_CHOICES, max_length=12, default='addition')
    contract_value_impact = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                                help_text="Signed change to contract value (+ addition / − omission)")
    time_impact_days = models.IntegerField(default=0)

    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')
    revised_contract_value = models.DecimalField(max_digits=20, decimal_places=3, null=True, blank=True,
                                                 help_text="Contract value after this VO was implemented")

    requested_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='requested_variation_orders'
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='decided_variation_orders'
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_variation_orders'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Variation Order"
        verbose_name_plural = "Variation Orders"
        ordering = ['-created_at']
        unique_together = [['contract', 'vo_no']]
        indexes = [
            models.Index(fields=['contract', 'status']),
            models.Index(fields=['company', 'status']),
        ]

    def get_notification_id(self):
        return self.pk

    def __str__(self):
        return f"VO {self.vo_no} | {self.contract_value_impact} ({self.status})"


class VariationOrderLine(models.Model):
    """A BOQ-level change carried by a VariationOrder."""

    ACTION_CHOICES = (
        ('add', 'Add Quantity'),
        ('omit', 'Omit Quantity'),
        ('rate_change', 'Rate Change'),
        ('new_item', 'New Item'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    variation_order = models.ForeignKey(VariationOrder, on_delete=models.CASCADE, related_name='lines')
    action = models.CharField(choices=ACTION_CHOICES, max_length=12, default='add')
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', null=True, blank=True, on_delete=models.PROTECT,
        related_name='variation_lines', help_text="Existing BOQ line affected (null for new_item).",
    )
    new_item_payload = models.JSONField(null=True, blank=True,
                                        help_text="For new_item: {code, description, unit, quantity, rate}.")
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    rate = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                 help_text="Signed value impact of this line")
    applied = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Variation Order Line"
        verbose_name_plural = "Variation Order Lines"
        ordering = ['created_at']
        indexes = [models.Index(fields=['variation_order'])]

    def __str__(self):
        return f"VOLine {self.action} {self.amount} (VO {self.variation_order_id})"
