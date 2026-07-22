"""
Planning & Forecasting — Phase 11 Work-In-Progress (WIP) subledger.

Relocated from ``inventory_management/work_in_progress`` (material-lifecycle chunk B1)
into Planning & Forecasting, where WIP belongs alongside construction contract cost
control. It accumulates project consumption into a WIP asset and tracks its relief to
COGS. Material Issue is the first feeder (project-tagged consumption → Dr WIP / Cr
Inventory); labour / overhead / subcontract feed the same ledger (the source is generic
via content-type). WIP is relieved to COGS by an explicit relief document (F1) or by POC
revenue recognition (F2).

  WIPEntry   — one capitalized (or relieved) cost row, tied to a source document.
  WIPBalance — running capitalized − relieved per (project, cost_center, category).

Field shapes are kept identical to the inventory original so the relocation migration is
a clean column-for-column copy. Money is base currency; UUID PKs; `ModelSettings`-style
decimals (18,3) to match planning amounts.
"""

import uuid
from decimal import Decimal

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from cost_center.models import CostCenter
from inventory_management.models import ItemCategory

_ZERO = Decimal('0')


class WIPEntryStatus(models.TextChoices):
    CAPITALIZED = 'CAPITALIZED', 'Capitalized'
    RELIEVED = 'RELIEVED', 'Relieved'
    REVERSED = 'REVERSED', 'Reversed'


class WIPEntry(models.Model):
    """A single cost movement into (or out of) project WIP, tied to a source document."""

    ENTRY_DIRECTION = (
        ('CAPITALIZE', 'Capitalize (Dr WIP)'),
        ('RELIEVE', 'Relieve (Cr WIP)'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='wip_entries')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='wip_entries')
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_entries'
    )
    item_category = models.ForeignKey(
        ItemCategory, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_entries'
    )
    # BOQ budget line this cost belongs to, resolved by backtracking the source document
    # (GRN → PO line → requisition line → BOQ line). Null for general / non-budgeted
    # consumption. Lets WIP be reported and controlled against the BOQ budget per line.
    boq_budgeting_line = models.ForeignKey(
        'budgeting_and_estimation.BOQBudgetingLine', null=True, blank=True,
        on_delete=models.PROTECT, related_name='wip_entries',
    )

    direction = models.CharField(choices=ENTRY_DIRECTION, max_length=12, default='CAPITALIZE')
    amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                      help_text="Signed base value: + capitalize, − relieve")
    entry_date = models.DateField()
    status = models.CharField(choices=WIPEntryStatus.choices, max_length=12, default=WIPEntryStatus.CAPITALIZED)

    # Generic source document (Material Issue first; labour/overhead/subcontract/relief later).
    source_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True, on_delete=models.SET_NULL, related_name='wip_entries'
    )
    source_object_id = models.CharField(max_length=120, null=True, blank=True)

    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.SET_NULL, related_name='wip_entries'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_wip_entries'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "WIP Entry"
        verbose_name_plural = "WIP Entries"
        ordering = ['-entry_date', '-created_at']
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['source_content_type', 'source_object_id']),
            models.Index(fields=['project', 'cost_center', 'item_category']),
            models.Index(fields=['project', 'boq_budgeting_line']),
        ]

    def __str__(self):
        return f"WIP[{self.direction}] {self.amount_base} → {self.project_id}"


class WIPBalance(models.Model):
    """Running WIP balance (capitalized − relieved) per (project, cost_center, category)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='wip_balances')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='wip_balances')
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_balances'
    )
    item_category = models.ForeignKey(
        ItemCategory, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_balances'
    )
    boq_budgeting_line = models.ForeignKey(
        'budgeting_and_estimation.BOQBudgetingLine', null=True, blank=True,
        on_delete=models.PROTECT, related_name='wip_balances',
    )

    capitalized_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    relieved_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "WIP Balance"
        verbose_name_plural = "WIP Balances"
        ordering = ['project']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'cost_center', 'item_category', 'boq_budgeting_line'],
                name='uniq_pf_wip_balance_dimension',
                # Treat a NULL BOQ line as a single value so non-budgeted consumption keeps
                # exactly one balance row per (project, cost_center, category). Requires
                # PG 15+ (already used elsewhere in this codebase).
                nulls_distinct=False,
            ),
        ]
        indexes = [
            models.Index(fields=['project']),
            models.Index(fields=['project', 'boq_budgeting_line']),
        ]

    @property
    def outstanding_base(self):
        return (self.capitalized_base or _ZERO) - (self.relieved_base or _ZERO)

    def __str__(self):
        return f"WIPBalance {self.project_id}: {self.outstanding_base}"


class WIPReliefDocument(models.Model):
    """
    An explicit, approvable cost transfer that relieves capitalized WIP to COGS
    (``Dr COGS / Cr WIP``). Relief is triggered manually, at a milestone/completion,
    or automatically by POC revenue recognition (F2 reuses this same document + the
    one relief posting path). Each line targets a ``WIPBalance`` dimension
    (cost_center, item_category) and may not exceed that balance's outstanding WIP.
    """

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('reversed', 'Reversed'),
        ('rejected', 'Rejected'),
    )
    TRIGGER_CHOICES = (
        ('manual', 'Manual'),
        ('milestone', 'Milestone'),
        ('completion', 'Completion'),
        ('poc', 'POC Revenue Recognition'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='wip_relief_documents')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='wip_relief_documents')
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='wip_relief_documents',
    )

    relief_no = models.CharField(max_length=60, help_text="Sequential per company")
    trigger = models.CharField(choices=TRIGGER_CHOICES, max_length=12, default='manual')
    relief_date = models.DateField()
    narration = models.TextField(blank=True, default="")
    total_amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                             help_text="Σ line amounts relieved (base currency)")

    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.SET_NULL, related_name='wip_relief_documents'
    )
    # Set when relief originates from a POC run (F2), so the two never double-relieve.
    source_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True, on_delete=models.SET_NULL, related_name='wip_relief_documents'
    )
    source_object_id = models.CharField(max_length=120, null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_wip_reliefs'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "WIP Relief Document"
        verbose_name_plural = "WIP Relief Documents"
        ordering = ['-relief_date', '-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'status']),
            models.Index(fields=['source_content_type', 'source_object_id']),
        ]

    def get_notification_id(self):
        return self.pk

    def __str__(self):
        return f"WIP Relief {self.relief_no} | {self.total_amount_base} ({self.status})"


class WIPReliefLine(models.Model):
    """One relief amount against a (project, cost_center, item_category) WIP balance."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(WIPReliefDocument, on_delete=models.CASCADE, related_name='lines')
    cost_center = models.ForeignKey(
        CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_relief_lines'
    )
    item_category = models.ForeignKey(
        ItemCategory, null=True, blank=True, on_delete=models.PROTECT, related_name='wip_relief_lines'
    )
    boq_budgeting_line = models.ForeignKey(
        'budgeting_and_estimation.BOQBudgetingLine', null=True, blank=True,
        on_delete=models.PROTECT, related_name='wip_relief_lines',
    )
    amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "WIP Relief Line"
        verbose_name_plural = "WIP Relief Lines"
        ordering = ['created_at']
        indexes = [models.Index(fields=['document'])]

    def __str__(self):
        return f"WIPReliefLine {self.amount_base} (doc {self.document_id})"
