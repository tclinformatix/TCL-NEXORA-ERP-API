"""
Planning & Forecasting — Phase 11 construction contract finance mechanics.

The money-side ledgers that hang off contracts and (later) subcontract packages:
  RetentionLedger        — retention held / released across bills (IPC & RA).
  AdvancePayment         — mobilization / material / plant advances.
  AdvanceRecoverySchedule— per-bill recovery of an advance.
  PriceEscalation        — formula-based escalation per period (cost-index clauses).

Retention & advance post to dedicated GL clearing accounts (configured on
`ConstructionAccountingConfig`), never to AIT. The `package` FK to a subcontract
package is added in chunk I1; the `applied_to_ipc` FK on PriceEscalation in E2.
"""

import uuid

from django.db import models

from snapshot.models import EmployeeModelSnapshot


class RetentionLedger(models.Model):
    """Retention held/released across client IPCs and subcontractor RA bills."""

    BILL_TYPE_CHOICES = (('ipc', 'Interim Payment Certificate'), ('ra', 'Running-Account Bill'))
    RELEASE_TRIGGER_CHOICES = (
        ('milestone', 'Milestone'),
        ('completion', 'Completion'),
        ('dlp_expiry', 'Defect Liability Period Expiry'),
        ('manual', 'Manual'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', null=True, blank=True,
        on_delete=models.CASCADE, related_name='retention_ledger',
    )
    package = models.ForeignKey(
        'planning_and_forecasting.SubcontractPackage', null=True, blank=True,
        on_delete=models.CASCADE, related_name='retention_ledger',
        help_text="Set for subcontractor RA-bill retention (vs contract for client IPC retention).",
    )
    bill_type = models.CharField(choices=BILL_TYPE_CHOICES, max_length=4)
    bill_ref = models.CharField(max_length=120, help_text="IPC/RA id or number this retention row belongs to")
    held_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    released_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    balance = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="held − released")
    release_trigger = models.CharField(choices=RELEASE_TRIGGER_CHOICES, max_length=12, null=True, blank=True)
    released_at = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Retention Ledger"
        verbose_name_plural = "Retention Ledger"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['contract', 'bill_type'])]

    def __str__(self):
        return f"Retention[{self.bill_type}] held {self.held_amount} bal {self.balance}"


class AdvancePayment(models.Model):
    """A mobilization / material / plant advance paid (to SC) or received (from client)."""

    ADVANCE_TYPE_CHOICES = (
        ('mobilization', 'Mobilization'),
        ('material', 'Material'),
        ('plant', 'Plant & Machinery'),
    )
    STATUS_CHOICES = (
        ('outstanding', 'Outstanding'),
        ('partially_recovered', 'Partially Recovered'),
        ('recovered', 'Fully Recovered'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', null=True, blank=True,
        on_delete=models.CASCADE, related_name='advances',
    )
    package = models.ForeignKey(
        'planning_and_forecasting.SubcontractPackage', null=True, blank=True,
        on_delete=models.CASCADE, related_name='advances',
        help_text="Set for an advance paid to a subcontractor (vs contract for a client advance).",
    )
    advance_type = models.CharField(choices=ADVANCE_TYPE_CHOICES, max_length=15, default='mobilization')
    advance_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    paid_date = models.DateField(null=True, blank=True)
    recovery_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0,
                                       help_text="% of each bill applied to recover this advance")
    balance = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Outstanding to recover")
    status = models.CharField(choices=STATUS_CHOICES, max_length=20, default='outstanding')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_advances'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Advance Payment"
        verbose_name_plural = "Advance Payments"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['contract', 'status'])]

    def __str__(self):
        return f"Advance[{self.advance_type}] {self.advance_amount} bal {self.balance}"


class AdvanceRecoverySchedule(models.Model):
    """One recovery of an advance against a specific bill."""

    BILL_TYPE_CHOICES = (('ipc', 'Interim Payment Certificate'), ('ra', 'Running-Account Bill'))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    advance = models.ForeignKey(AdvancePayment, on_delete=models.CASCADE, related_name='recoveries')
    bill_type = models.CharField(choices=BILL_TYPE_CHOICES, max_length=4)
    bill_ref = models.CharField(max_length=120)
    recovery_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    recovered_at = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Advance Recovery"
        verbose_name_plural = "Advance Recoveries"
        ordering = ['-recovered_at']
        indexes = [models.Index(fields=['advance'])]

    def __str__(self):
        return f"Recovery {self.recovery_amount} of advance {self.advance_id}"


class PriceEscalation(models.Model):
    """Formula-based price escalation for a contract period (cost-index clause)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', on_delete=models.CASCADE, related_name='escalations',
    )
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)
    base_indices = models.JSONField(null=True, blank=True, help_text="Base-period cost indices {index: value}")
    current_indices = models.JSONField(null=True, blank=True, help_text="Current-period cost indices {index: value}")
    escalation_factor = models.DecimalField(max_digits=12, decimal_places=6, default=0,
                                            help_text="Computed escalation factor for the period")
    applicable_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                           help_text="Work value the factor is applied to")
    escalation_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                            help_text="applicable_value × escalation_factor")
    applied_to_ipc = models.ForeignKey(
        'planning_and_forecasting.InterimPaymentCertificate', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='applied_escalations',
        help_text="IPC this escalation was billed on (set when an IPC consumes it)",
    )

    computed_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='computed_escalations'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Price Escalation"
        verbose_name_plural = "Price Escalations"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['contract'])]

    def __str__(self):
        return f"Escalation {self.escalation_amount} (factor {self.escalation_factor})"
