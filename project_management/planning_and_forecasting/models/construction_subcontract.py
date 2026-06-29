"""
Planning & Forecasting — Phase 11 subcontract management (mixed self + sub).

A `SubcontractPackage` lets a scope package to a subcontractor (`supplier_management.Supplier`)
or marks it self-executed; `SubcontractBOQLine` tracks subcontractor vs client rates (margin);
a `WorkOrder` instructs execution by a subcontractor or an own crew/team; and
`MaterialIssueToSubcontractor` records our material issued to a subcontractor (recovered on the
RA bill — §2A.4). A `WorkOrder`/package is its **own commitment** — it does NOT reuse the
PO/GRN goods pipeline (the hybrid AP rule); commitment value feeds the WIP report's committed
costs and the subcontractor RA bill (I2) posts the net payable into the existing AP layer.
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project


class SubcontractPackage(models.Model):
    """A scope package let to a subcontractor (or marked self-execution)."""

    EXECUTION_MODE_CHOICES = (('self', 'Self-execution'), ('subcontract', 'Subcontract'))
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('awarded', 'Awarded'),
        ('active', 'Active'),
        ('completed', 'Completed'),
        ('closed', 'Closed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='subcontract_packages')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='subcontract_packages')
    execution_mode = models.CharField(choices=EXECUTION_MODE_CHOICES, max_length=12, default='subcontract')
    subcontractor = models.ForeignKey(
        'supplier_management.Supplier', null=True, blank=True, on_delete=models.PROTECT,
        related_name='subcontract_packages', help_text="Vendor master (null when self-executed).",
    )

    package_no = models.CharField(max_length=60)
    title = models.CharField(max_length=200)
    scope_tasks = models.ManyToManyField('planning_and_forecasting.ScheduleTask', blank=True,
                                         related_name='subcontract_packages')
    scope_works = models.ManyToManyField('project_management.ProjectWorks', blank=True,
                                        related_name='subcontract_packages')

    package_value = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    currency = models.ForeignKey('accounting.Currency', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='subcontract_packages')
    retention_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    advance_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    advance_recovery_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    is_back_to_back = models.BooleanField(default=False, help_text="Mirrors the client contract terms.")

    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')
    awarded_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_subcontract_packages'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Subcontract Package"
        verbose_name_plural = "Subcontract Packages"
        ordering = ['-created_at']
        unique_together = [['project', 'package_no']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['project', 'status']),
        ]

    def __str__(self):
        return f"Package {self.package_no} | {self.package_value} ({self.status})"


class SubcontractBOQLine(models.Model):
    """Subcontractor rate vs client BOQ rate (margin tracking)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    package = models.ForeignKey(SubcontractPackage, on_delete=models.CASCADE, related_name='boq_lines')
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', null=True, blank=True, on_delete=models.PROTECT,
        related_name='subcontract_boq_lines',
    )
    description = models.TextField(blank=True, default="")
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    sub_rate = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    client_rate = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="Snapshot for margin.")
    amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    unit = models.ForeignKey('inventory_management.UnitOfMeasure', null=True, blank=True,
                             on_delete=models.PROTECT, related_name='subcontract_boq_lines')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Subcontract BOQ Line"
        verbose_name_plural = "Subcontract BOQ Lines"
        ordering = ['created_at']
        indexes = [models.Index(fields=['package'])]

    def __str__(self):
        return f"SubBOQ {self.amount} (pkg {self.package_id})"


class WorkOrder(models.Model):
    """Instruction to execute work — issued to a subcontractor or an own crew/team."""

    ISSUED_TO_CHOICES = (('subcontractor', 'Subcontractor'), ('own_team', 'Own Team'))
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('issued', 'Issued'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
        ('closed', 'Closed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='work_orders')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='work_orders')
    package = models.ForeignKey(SubcontractPackage, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='work_orders')
    issued_to_type = models.CharField(choices=ISSUED_TO_CHOICES, max_length=14, default='subcontractor')
    subcontractor = models.ForeignKey(
        'supplier_management.Supplier', null=True, blank=True, on_delete=models.PROTECT, related_name='work_orders',
    )
    team = models.ForeignKey('planning_and_forecasting.Team', null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='work_orders')

    wo_no = models.CharField(max_length=60)
    scope_description = models.TextField(blank=True, default="")
    schedule_task = models.ForeignKey('planning_and_forecasting.ScheduleTask', null=True, blank=True,
                                      on_delete=models.SET_NULL, related_name='work_orders')
    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    value = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')

    issued_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='issued_work_orders'
    )
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_work_orders'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Work Order"
        verbose_name_plural = "Work Orders"
        ordering = ['-created_at']
        unique_together = [['project', 'wo_no']]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['package', 'status']),
        ]

    def __str__(self):
        return f"WO {self.wo_no} | {self.value} ({self.status})"


class MaterialIssueToSubcontractor(models.Model):
    """Our material issued to a subcontractor — value recovered on the RA bill (§2A.4)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT,
                                related_name='material_issues_to_sc')
    package = models.ForeignKey(SubcontractPackage, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='material_issues')
    work_order = models.ForeignKey(WorkOrder, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='material_issues')
    subcontractor = models.ForeignKey(
        'supplier_management.Supplier', null=True, blank=True, on_delete=models.PROTECT,
        related_name='material_issues_to_sc',
    )
    # Reference into the inventory material-issue that physically moved the stock.
    material_issue_ref = models.CharField(max_length=120, null=True, blank=True)
    item_ref = models.CharField(max_length=120, null=True, blank=True)
    issued_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    issue_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                      help_text="Recoverable value (charged back on the RA bill).")
    recovered_value = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    issue_date = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Material Issue to Subcontractor"
        verbose_name_plural = "Material Issues to Subcontractor"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['package']),
            models.Index(fields=['work_order']),
        ]

    @property
    def outstanding_recovery(self):
        from decimal import Decimal
        return (self.issue_value or Decimal('0')) - (self.recovered_value or Decimal('0'))

    def __str__(self):
        return f"MaterialToSC {self.issue_value} (pkg {self.package_id})"
