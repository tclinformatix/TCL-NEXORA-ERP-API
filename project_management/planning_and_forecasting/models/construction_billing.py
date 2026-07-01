"""
Planning & Forecasting — Phase 11 client billing (Interim Payment Certificates).

`InterimPaymentCertificate` (IPC) is the **receivable** side of construction delivery:
it aggregates certified `WorkMeasurement` value for a period, applies escalation,
retention, advance recovery and VAT, and on certification posts `Dr AR / Cr Revenue`
(+ retention receivable / advance recovered / VAT) via `PostingEngine`. `BillingMeasurement`
links the measurements consumed by a bill (client IPC here; subcontractor RA in I2) so the
same measured quantity is never billed twice on the same side.
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class InterimPaymentCertificate(models.Model):
    """Client interim payment certificate (receivable)."""

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('certified', 'Certified'),
        ('invoiced', 'Invoiced'),
        ('received', 'Received'),
        ('rejected', 'Rejected'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='ipcs')
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', on_delete=models.PROTECT, related_name='ipcs',
    )
    ipc_no = models.CharField(max_length=60, help_text="Sequential per contract")
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)

    gross_work_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                           help_text="Σ measured value billed this certificate")
    escalation_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    retention_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    advance_recovery_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    tax_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                     help_text="Client-withheld tax at source (reporting)")
    vat_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    previous_cum_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                             help_text="Cumulative certified value before this IPC")
    net_certified_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                               help_text="gross + escalation − retention − advance recovery + vat − tax")

    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')
    receipt_ref = models.CharField(max_length=120, null=True, blank=True,
                                   help_text="Human-readable receipt_no of the linked accounting.receipt_management.Receipt")
    client_receipt = models.ForeignKey(
        'receipt_management.Receipt', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='construction_ipcs',
        help_text="The posted client collection (Dr Bank / Cr AR) recorded against this IPC.",
    )
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.SET_NULL, related_name='construction_ipcs'
    )

    certified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='certified_ipcs'
    )
    certified_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_ipcs'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Interim Payment Certificate"
        verbose_name_plural = "Interim Payment Certificates"
        ordering = ['-created_at']
        unique_together = [['contract', 'ipc_no']]
        indexes = [
            models.Index(fields=['contract', 'ipc_no']),
            models.Index(fields=['company', 'status']),
        ]

    def get_notification_id(self):
        return self.pk

    def __str__(self):
        return f"IPC {self.ipc_no} | net {self.net_certified_amount} ({self.status})"


class RevenueRecognitionRun(models.Model):
    """
    A percentage-of-completion (POC) revenue-recognition run for a contract as of a date.

    Recognises revenue over time and reconciles it to billing (IPC, E2): the difference
    between recognised and billed is parked as an **unbilled receivable** (recognised >
    billed) or **deferred revenue** (billed > recognised). The matching cost is realised by
    relieving WIP → COGS through the F1 relief path (`wip_relief`), keeping WIP relief the
    single cost truth. Snapshots every input so the run is auditable and reproducible.
    """

    METHOD_CHOICES = (
        ('cost_to_cost', 'Cost-to-cost'),
        ('measured', 'Measured % (BOQ quantity)'),
        ('manual', 'Manual %'),
    )
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('posted', 'Posted'),
        ('reversed', 'Reversed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='revenue_recognition_runs')
    contract = models.ForeignKey(
        'planning_and_forecasting.Contract', on_delete=models.PROTECT, related_name='revenue_recognition_runs',
    )
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='revenue_recognition_runs',
    )

    run_no = models.CharField(max_length=60, help_text="Sequential per contract")
    method = models.CharField(choices=METHOD_CHOICES, max_length=14, default='cost_to_cost')
    as_of_date = models.DateField()
    period_label = models.CharField(max_length=40, blank=True, default="")

    percent_complete = models.DecimalField(max_digits=9, decimal_places=3, default=0, help_text="0–100")
    contract_value_snapshot = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    estimated_cost_snapshot = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    cost_incurred_to_date = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                                help_text="Σ WIP capitalized for the project")

    recognised_revenue_to_date = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    recognised_cost_to_date = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    period_revenue = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    period_cost = models.DecimalField(max_digits=20, decimal_places=3, default=0)

    billed_to_date = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                         help_text="Σ certified IPC revenue (gross + escalation)")
    unbilled_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                          help_text="Contract asset: recognised > billed")
    deferred_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                          help_text="Contract liability: billed > recognised")

    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='draft')
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='revenue_recognition_runs',
    )
    wip_relief = models.ForeignKey(
        'planning_and_forecasting.WIPReliefDocument', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='revenue_recognition_runs', help_text="The POC-driven WIP relief (Dr COGS / Cr WIP).",
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_revrec_runs'
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Revenue Recognition Run"
        verbose_name_plural = "Revenue Recognition Runs"
        ordering = ['-as_of_date', '-created_at']
        unique_together = [['contract', 'run_no']]
        indexes = [
            models.Index(fields=['contract', 'status']),
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return f"RevRec {self.run_no} | {self.percent_complete}% ({self.status})"


class BillingMeasurement(models.Model):
    """Links a `WorkMeasurement` to a bill (client IPC and/or subcontractor RA)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_measurement = models.ForeignKey(
        'planning_and_forecasting.WorkMeasurement', on_delete=models.PROTECT, related_name='billing_links',
    )
    ipc = models.ForeignKey(
        InterimPaymentCertificate, null=True, blank=True, on_delete=models.CASCADE, related_name='billing_measurements',
    )
    ra_bill = models.ForeignKey(
        'planning_and_forecasting.SubcontractorRABill', null=True, blank=True, on_delete=models.CASCADE,
        related_name='billing_measurements',
    )
    billed_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    billed_value = models.DecimalField(max_digits=20, decimal_places=3, default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Billing Measurement"
        verbose_name_plural = "Billing Measurements"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['ipc']),
            models.Index(fields=['work_measurement']),
        ]

    def __str__(self):
        return f"BillingMeasurement {self.billed_value} (WM {self.work_measurement_id})"


class SubcontractorRABill(models.Model):
    """
    A subcontractor running-account (RA) bill — the **payable** side of construction
    delivery. A first-class Phase-11 document that owns construction-specific logic
    (measurement, retention, advance recovery, escalation, material recovery, cumulative
    billing). On certification it posts the net payable into the **existing AP layer** via
    `PostingEngine` (Dr WIP/Subcontract / Cr AP + retention/advance/material/AIT/VAT legs)
    and is settled through `accounting.payment_management.Payment`. It does NOT reuse the
    PO/GRN goods pipeline (the hybrid AP rule).
    """

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('certified', 'Certified'),
        ('posted_to_ap', 'Posted to AP'),
        ('paid', 'Paid'),
        ('rejected', 'Rejected'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='subcontractor_ra_bills')
    package = models.ForeignKey(
        'planning_and_forecasting.SubcontractPackage', on_delete=models.PROTECT, related_name='ra_bills',
    )
    work_order = models.ForeignKey(
        'planning_and_forecasting.WorkOrder', null=True, blank=True, on_delete=models.SET_NULL, related_name='ra_bills',
    )
    subcontractor = models.ForeignKey(
        'supplier_management.Supplier', on_delete=models.PROTECT, related_name='ra_bills',
    )

    ra_no = models.CharField(max_length=60, help_text="Sequential running-account no per package")
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)

    previous_cum_value = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    gross_work_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                           help_text="Σ this-bill measured value (cumulative − previous)")
    material_recovery_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                                   help_text="Value of our material issued to the SC, recovered here")
    retention_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    advance_recovery_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    escalation_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    ait_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Withholding tax")
    vat_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    net_payable_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                             help_text="gross + escalation − material − retention − advance − ait + vat")

    status = models.CharField(choices=STATUS_CHOICES, max_length=14, default='draft')
    ap_payable_ref = models.CharField(max_length=120, null=True, blank=True,
                                      help_text="Reference for the AP payable posted on certify")
    payment = models.ForeignKey(
        'payment_management.Payment', null=True, blank=True, on_delete=models.SET_NULL, related_name='construction_ra_bills',
    )
    payment_ref = models.CharField(max_length=120, null=True, blank=True)
    journal_entry = models.ForeignKey(
        'accounting.JournalEntry', null=True, blank=True, on_delete=models.SET_NULL, related_name='construction_ra_bills',
    )

    certified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='certified_ra_bills'
    )
    certified_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_ra_bills'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Subcontractor RA Bill"
        verbose_name_plural = "Subcontractor RA Bills"
        ordering = ['-created_at']
        unique_together = [['package', 'ra_no']]
        indexes = [
            models.Index(fields=['package', 'ra_no']),
            models.Index(fields=['company', 'status']),
        ]

    def get_notification_id(self):
        return self.pk

    def __str__(self):
        return f"RA {self.ra_no} | net {self.net_payable_amount} ({self.status})"
