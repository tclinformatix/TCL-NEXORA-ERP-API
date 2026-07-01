"""
Planning & Forecasting — Phase 11 site execution.

Daily/periodic site records that feed cost, schedule and the AI feature store:
  MaterialReconciliation — BOQ-theoretical vs issued vs consumed vs measured; wastage.
  EquipmentLog           — daily plant & machinery utilisation / fuel / breakdown.
  DailyProgressReport / DPRLine — site diary; weather lost-hours → Phase 4 DelayEvent.
  ProductivityNorm       — expected crew output, compared against measured actuals.

No GL — these are operational records. They reference inventory / Phase 2 resources /
Phase 1 schedule by FK or reference string.
"""

import uuid
from decimal import Decimal

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project

_ZERO = Decimal('0')


class MaterialReconciliation(models.Model):
    """Planned (BOQ theoretical) vs issued vs consumed vs measured output; wastage."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='material_reconciliations')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='material_reconciliations')
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='material_reconciliations',
    )
    item_ref = models.CharField(max_length=120, null=True, blank=True, help_text="Inventory item reference")

    theoretical_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="From BOQ norm")
    issued_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="From inventory issues")
    consumed_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    measured_output_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    wastage_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    wastage_pct = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    wastage_value = models.DecimalField(max_digits=20, decimal_places=3, default=0)

    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)
    reconciled_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='material_reconciliations'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Material Reconciliation"
        verbose_name_plural = "Material Reconciliations"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['project']), models.Index(fields=['boq_line'])]

    def __str__(self):
        return f"Reconciliation {self.item_ref or self.boq_line_id}: wastage {self.wastage_qty}"


class EquipmentLog(models.Model):
    """Daily plant & machinery log (utilisation / fuel / breakdown)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='equipment_logs')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='equipment_logs')
    resource = models.ForeignKey(
        'planning_and_forecasting.Resource', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='equipment_logs', help_text="Phase 2 machine/vehicle resource",
    )

    log_date = models.DateField()
    working_hours = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    idle_hours = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    breakdown_hours = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    fuel_qty = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    fuel_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    hire_cost = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    operator_ref = models.CharField(max_length=120, null=True, blank=True)
    location_ref = models.CharField(max_length=120, null=True, blank=True)
    remarks = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Equipment Log"
        verbose_name_plural = "Equipment Logs"
        ordering = ['-log_date', '-created_at']
        indexes = [models.Index(fields=['project', 'log_date']), models.Index(fields=['resource', 'log_date'])]

    @property
    def utilisation_pct(self):
        total = (self.working_hours or _ZERO) + (self.idle_hours or _ZERO) + (self.breakdown_hours or _ZERO)
        if total <= _ZERO:
            return _ZERO
        return ((self.working_hours or _ZERO) / total * Decimal('100')).quantize(Decimal('0.01'))

    def __str__(self):
        return f"EquipmentLog {self.resource_id} {self.log_date}: {self.working_hours}h"


class DailyProgressReport(models.Model):
    """Daily progress report / site diary."""

    WEATHER_CHOICES = (
        ('clear', 'Clear'),
        ('rain', 'Rain'),
        ('storm', 'Storm'),
        ('extreme_heat', 'Extreme Heat'),
        ('other', 'Other'),
    )
    STATUS_CHOICES = (('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='daily_progress_reports')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='daily_progress_reports')
    report_date = models.DateField()
    location_ref = models.CharField(max_length=120, default="", blank=True)
    weather = models.CharField(choices=WEATHER_CHOICES, max_length=15, default='clear')
    weather_lost_hours = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    summary = models.TextField(blank=True, default="")
    issues = models.TextField(blank=True, default="")
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')
    delay_event_ref = models.CharField(max_length=120, null=True, blank=True,
                                       help_text="Phase 4 DelayEvent created from weather lost-hours")

    prepared_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='prepared_dprs'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Daily Progress Report"
        verbose_name_plural = "Daily Progress Reports"
        ordering = ['-report_date', '-created_at']
        unique_together = [['project', 'report_date', 'location_ref']]
        indexes = [models.Index(fields=['project', 'report_date'])]

    def __str__(self):
        return f"DPR {self.project_id} {self.report_date} ({self.status})"


class DPRLine(models.Model):
    """A line on a daily progress report (labour / equipment / work done / material)."""

    LINE_TYPE_CHOICES = (
        ('labour', 'Labour'),
        ('equipment', 'Equipment'),
        ('work_done', 'Work Done'),
        ('material', 'Material'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dpr = models.ForeignKey(DailyProgressReport, on_delete=models.CASCADE, related_name='lines')
    line_type = models.CharField(choices=LINE_TYPE_CHOICES, max_length=12, default='work_done')
    trade_resource_ref = models.CharField(max_length=160, null=True, blank=True)
    headcount = models.IntegerField(null=True, blank=True)
    hours = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True)
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', null=True, blank=True, on_delete=models.SET_NULL, related_name='dpr_lines',
    )
    quantity_done = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    remarks = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "DPR Line"
        verbose_name_plural = "DPR Lines"
        ordering = ['created_at']
        indexes = [models.Index(fields=['dpr'])]

    def __str__(self):
        return f"DPRLine {self.line_type} (dpr {self.dpr_id})"


class ProductivityNorm(models.Model):
    """Expected crew output per day, compared against measured actuals."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='productivity_norms')
    work_breakdown = models.ForeignKey(
        'project_management.WorkBreakdown', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='productivity_norms',
    )
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='productivity_norms',
    )
    crew_definition = models.CharField(max_length=200, help_text="e.g. 1 mason + 2 helpers")
    expected_output_per_day = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit = models.ForeignKey('inventory_management.UnitOfMeasure', null=True, blank=True,
                             on_delete=models.PROTECT, related_name='productivity_norms')
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Productivity Norm"
        verbose_name_plural = "Productivity Norms"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'is_active'])]

    def __str__(self):
        return f"Norm {self.crew_definition}: {self.expected_output_per_day}/day"
