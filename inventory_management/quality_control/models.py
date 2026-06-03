"""
Quality Control Inspection models
=================================
QC Inspection is a controlled document raised against an APPROVED GRN. On GRN
approval all received goods are booked into the QUARANTINE stock bucket; the QC
inspection dispositions them line by line:

    ACCEPT          → release accepted qty QUARANTINE → AVAILABLE
    CONDITIONAL     → release accepted qty (flagged), optional price adjustment
    REJECT_RETURN   → withdraw rejected qty from QUARANTINE + supplier Debit Note
    REJECT_SCRAP    → withdraw rejected qty from QUARANTINE + loss write-off

Follows GoodsReceiptNote conventions (UUID pk, EmployeeModelSnapshot audit FKs,
full_clean() in save(), signatory-driven approval).
"""

import uuid
from decimal import Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

_ZERO = Decimal('0')


class QCInspectionStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'


class QCInspectionType(models.TextChoices):
    FULL = 'FULL', 'Full Inspection'
    SAMPLING = 'SAMPLING', 'Sampling Inspection'


class QCLineDisposition(models.TextChoices):
    ACCEPT = 'ACCEPT', 'Accept'
    CONDITIONAL = 'CONDITIONAL', 'Conditional / Rework Accept'
    REJECT_RETURN = 'REJECT_RETURN', 'Reject — Return to Vendor'
    REJECT_SCRAP = 'REJECT_SCRAP', 'Reject — Scrap / Write-off'


class QCChecklistResultChoice(models.TextChoices):
    PASS = 'PASS', 'Pass'
    FAIL = 'FAIL', 'Fail'


class QCInspection(models.Model):

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False,
        null=False, blank=False,
    )

    # QC Number — auto-generated on first save: {company}-QC-{YYMMDD}-{serial}
    qc_no = models.CharField(null=False, blank=False, max_length=50, unique=True)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='qc_inspections',
    )

    # Source GRN — goods must already be received into quarantine (GRN APPROVED)
    grn = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNote', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='qc_inspections',
    )

    status = models.CharField(
        max_length=20, null=False, blank=False,
        choices=QCInspectionStatus.choices,
        default=QCInspectionStatus.DRAFT,
    )

    inspection_type = models.CharField(
        max_length=20, null=False, blank=False,
        choices=QCInspectionType.choices,
        default=QCInspectionType.FULL,
    )

    overall_remarks = models.TextField(null=True, blank=True)

    # Inspection
    inspected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='performed_qc_inspections',
    )
    inspected_at = models.DateTimeField(null=True, blank=True)

    # Approval
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='approved_qc_inspections',
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Rejection (of the QC document itself, via signatory)
    rejected_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='rejected_qc_inspections',
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_qc_inspections',
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_qc_inspections',
    )

    class Meta:
        app_label = 'quality_control'
        verbose_name = 'QC Inspection'
        verbose_name_plural = 'QC Inspections'
        ordering = ['-created_at', '-qc_no']
        indexes = [
            models.Index(fields=['qc_no']),
            models.Index(fields=['status']),
            models.Index(fields=['grn']),
            models.Index(fields=['created_at']),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and not self.qc_no:
            self.qc_no = self._generate_qc_no()
        self.full_clean()
        super().save(*args, **kwargs)

    def _generate_qc_no(self):
        """
        Generate QC number: {company_short_name}-QC-{YYMMDD}-{serial}
        Serial is continuously incrementing. Mirrors GoodsReceiptNote._generate_grn_no.
        """
        date_str = timezone.now().strftime('%y%m%d')

        company_short_name = 'TCL'
        company_ref_id = getattr(self.created_by, 'company_reference_id', None)
        if company_ref_id:
            snapshot = (
                CompanyModelSnapShot.objects
                .filter(reference_id=company_ref_id)
                .values('company_short_name', 'company_name')
                .first()
            )
            if snapshot:
                company_short_name = (
                    snapshot['company_short_name']
                    or snapshot['company_name']
                    or 'TCL'
                )

        qc_prefix = f'{company_short_name}-QC-'

        last = (
            QCInspection.objects
            .filter(qc_no__startswith=qc_prefix)
            .order_by('-created_at')
            .first()
        )
        if last:
            try:
                serial = int(last.qc_no.rsplit('-', 1)[-1]) + 1
            except (ValueError, IndexError):
                serial = 1
        else:
            serial = 1

        return f'{qc_prefix}{date_str}-{serial}'

    def __str__(self):
        grn_no = self.grn.grn_no if self.grn_id else 'N/A'
        return f"QC: {self.qc_no} | GRN: {grn_no} | Status: {self.get_status_display()}"


class QCInspectionLine(models.Model):

    qc = models.ForeignKey(
        QCInspection, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='line_items',
    )

    line_no = models.PositiveIntegerField(
        null=False, blank=False, default=1,
        help_text="Line number within the QC inspection (auto-managed)",
    )

    # Back-reference to the GRN line being inspected
    grn_line = models.ForeignKey(
        'manage_material_recieve.GoodsReceiptNoteLineItem', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='qc_inspection_lines',
    )

    # Convenience FK to the item under inspection (derived from grn_line)
    item = models.ForeignKey(
        'inventory_management.Item', null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='qc_inspection_lines',
    )

    # Snapshot of quantity received into quarantine for this line
    received_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, null=False, blank=False, default=0,
    )

    # Inspection outcome
    inspected_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text="Quantity actually inspected (= received for FULL inspection)",
    )
    accepted_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text="Quantity accepted — released to AVAILABLE stock",
    )
    rejected_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text="Quantity rejected — withdrawn from QUARANTINE per disposition",
    )

    disposition = models.CharField(
        max_length=20, null=False, blank=False,
        choices=QCLineDisposition.choices,
        default=QCLineDisposition.ACCEPT,
        help_text="How the rejected quantity is handled",
    )

    defect_reason = models.TextField(
        null=True, blank=True,
        help_text="Reason / defect category when rejected_quantity > 0",
    )

    # Price deduction agreed for CONDITIONAL accept (base currency, per inspection)
    price_adjustment = models.DecimalField(
        max_digits=18, decimal_places=3, default=0,
        help_text="Agreed price deduction for conditional accept (base currency)",
    )

    remarks = models.TextField(null=True, blank=True)

    # Audit — creation
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='created_qc_inspection_lines',
    )

    # Audit — last update
    last_updated_at = models.DateTimeField(null=False, blank=False, auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='updated_qc_inspection_lines',
    )

    class Meta:
        app_label = 'quality_control'
        verbose_name = 'QC Inspection Line'
        verbose_name_plural = 'QC Inspection Lines'
        ordering = ['qc', 'line_no']
        unique_together = [['qc', 'line_no']]
        indexes = [
            models.Index(fields=['qc', 'line_no']),
            models.Index(fields=['grn_line']),
            models.Index(fields=['disposition']),
        ]

    def clean(self):
        errors = {}

        accepted = self.accepted_quantity or _ZERO
        rejected = self.rejected_quantity or _ZERO
        received = self.received_quantity or _ZERO

        if accepted < _ZERO:
            errors['accepted_quantity'] = 'Accepted quantity cannot be negative.'
        if rejected < _ZERO:
            errors['rejected_quantity'] = 'Rejected quantity cannot be negative.'

        if accepted + rejected > received:
            errors['accepted_quantity'] = (
                'Sum of accepted and rejected quantities cannot exceed received quantity.'
            )

        if rejected > _ZERO and not (self.defect_reason or '').strip():
            errors['defect_reason'] = (
                'A defect reason is required when rejected quantity is greater than zero.'
            )

        # Disposition must be consistent with the rejected quantity
        reject_dispositions = (
            QCLineDisposition.REJECT_RETURN, QCLineDisposition.REJECT_SCRAP,
        )
        if self.disposition in reject_dispositions and rejected <= _ZERO:
            errors['disposition'] = (
                'A reject disposition requires a rejected quantity greater than zero.'
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        qc_no = self.qc.qc_no if self.qc_id else 'N/A'
        item_name = getattr(self.item, 'name', 'N/A') if self.item_id else 'N/A'
        return f"Line {self.line_no}: {qc_no} | {item_name} — {self.get_disposition_display()}"


class QCChecklistResult(models.Model):
    """Optional per-line quality-parameter results (standard QC checklist)."""

    qc_line = models.ForeignKey(
        QCInspectionLine, null=False, blank=False,
        on_delete=models.CASCADE,
        related_name='checklist_results',
    )
    parameter = models.CharField(max_length=200, null=False, blank=False)
    expected = models.CharField(max_length=200, null=True, blank=True)
    actual = models.CharField(max_length=200, null=True, blank=True)
    result = models.CharField(
        max_length=10, null=False, blank=False,
        choices=QCChecklistResultChoice.choices,
        default=QCChecklistResultChoice.PASS,
    )

    class Meta:
        app_label = 'quality_control'
        verbose_name = 'QC Checklist Result'
        verbose_name_plural = 'QC Checklist Results'
        ordering = ['qc_line', 'parameter']
        indexes = [
            models.Index(fields=['qc_line']),
        ]

    def __str__(self):
        return f"{self.parameter}: {self.get_result_display()}"
