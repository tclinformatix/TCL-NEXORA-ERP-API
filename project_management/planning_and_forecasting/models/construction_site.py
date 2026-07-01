"""
Planning & Forecasting — Phase 11 construction site execution.

The heart of construction progress: `WorkMeasurement` records measured BOQ quantity
executed against a BOQ line / schedule task. Cumulative measured quantity drives
*physical* progress (cum_qty ÷ BOQ qty) and *physical earned value* (Σ cum_qty × rate),
which feed Phase 1 `TaskProgressLog` and Phase 4 EVM, and the client billing (IPC).

Later site-execution models (material reconciliation, equipment logs, DPR, productivity
norms) join this module in chunk J.
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project


class WorkMeasurement(models.Model):
    """Measured quantity executed against a BOQ item / task (construction progress)."""

    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('verified', 'Verified'),
        ('billed', 'Billed'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='work_measurements')
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='work_measurements')
    boq_line = models.ForeignKey(
        'boq_management.BOQHeaderLineItem', on_delete=models.PROTECT, related_name='work_measurements',
        help_text="The measured BOQ item (carries quantity, rate, unit)",
    )
    schedule_task = models.ForeignKey(
        'planning_and_forecasting.ScheduleTask', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='work_measurements',
        help_text="Ties the measurement to the schedule for physical EVM",
    )
    work_order = models.ForeignKey(
        'planning_and_forecasting.WorkOrder', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='work_measurements',
        help_text="The subcontract/own-crew work order this measurement is executed against",
    )

    location_ref = models.CharField(max_length=120, null=True, blank=True, help_text="Site / block / level")
    measurement_no = models.CharField(max_length=60, help_text="Sequential per project")
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)

    previous_cum_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                           help_text="Prior cumulative measured quantity")
    current_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                      help_text="Quantity measured this period")
    cumulative_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                         help_text="Running total (≤ BOQ qty unless an approved VO increased it)")
    rate_snapshot = models.DecimalField(max_digits=18, decimal_places=3, default=0,
                                        help_text="BOQ rate at the time of measurement")
    measured_value = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                         help_text="current_qty × rate_snapshot")

    is_joint_measurement = models.BooleanField(default=False, help_text="Client/consultant joint-measured")
    measured_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='measured_work'
    )
    verified_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='verified_work'
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_work_measurements'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Work Measurement"
        verbose_name_plural = "Work Measurements"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['project', 'boq_line']),
            models.Index(fields=['schedule_task']),
            models.Index(fields=['project', 'status']),
        ]

    def __str__(self):
        return f"WM {self.measurement_no} | {self.cumulative_qty} @ {self.rate_snapshot}"
