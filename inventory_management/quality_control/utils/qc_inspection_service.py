"""
QC Inspection Service
=====================
Orchestrates the QC inspection lifecycle and the disposition cascade that runs
on QC approval. Mirrors GRNApprovalService (signatory-driven).

  create_from_grn()        → seed a DRAFT QC + lines from an APPROVED GRN
  ensure_draft_for_grn()   → that, but idempotent: reuse an open DRAFT if there is one
  record_line_results()    → apply per-line accept/reject/disposition to a DRAFT QC
  submit_for_approval()    → DRAFT → PENDING_APPROVAL (creates ERPSignatoryApproval)
  post_approval_logic()    → static, signatory callback → _execute_disposition_cascade()
  post_rejection_logic()   → static, signatory callback → QC back to REJECTED
  get_main_status()        → static, current QC status for the signatory layer

Everything here is request-free and raises `ValidationError` rather than returning a
`Response`, so both the screens (through `QCUtils`) and bulk upload run the same rules.

Disposition cascade per line (atomic):
  accepted_quantity → release QUARANTINE → AVAILABLE
  rejected_quantity → REJECT_RETURN (Debit Note) / REJECT_SCRAP (write-off)
  CONDITIONAL       → release accepted (flagged) ± price-adjustment Debit Note
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_creation_service import (
    GRNCreationService,
)
from inventory_management.quality_control.models import (
    QCInspection, QCInspectionLine, QCInspectionStatus, QCLineDisposition,
)
from inventory_management.quality_control.utils.qc_stock_service import (
    QCStockDispositionService,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

NOTIFICATION_LINK_DICT = {
    'QC Inspection': 'inventory-management/qc-inspection/{id}?company_id={company_id}',
}

class QCInspectionService:

    def __init__(self):
        self._stock_service = QCStockDispositionService()

    # ── Creation ──────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_from_grn(self, grn, employee):
        """
        Seed a DRAFT QC inspection (one line per GRN line) from an APPROVED GRN.
        Goods are already in quarantine; QC will disposition them.
        """
        if grn.status != GoodsReceiptNoteStatus.APPROVED:
            raise ValidationError(
                f'QC inspection can only be created for an APPROVED GRN. '
                f'Current GRN status: {grn.get_status_display()}.'
            )
        if grn.is_reversed:
            raise ValidationError(f'GRN {grn.grn_no} has been reversed; cannot inspect.')

        # Block a second open QC for the same GRN
        existing = QCInspection.objects.filter(grn=grn).exclude(
            status=QCInspectionStatus.REJECTED,
        ).first()
        if existing:
            raise ValidationError(
                f'An active QC inspection ({existing.qc_no}) already exists for GRN {grn.grn_no}.'
            )

        # Both receipt sources have to resolve here. This used to read
        # `grn.purchase_order.purchaser` unconditionally, which raises
        # AttributeError for a REQUISITION_GENERAL receipt — those have no PO at
        # all. The service owns the walk for both sources.
        company = GRNCreationService.resolve_grn_company(grn)

        qc = QCInspection(
            company=company,
            grn=grn,
            status=QCInspectionStatus.DRAFT,
            created_by=employee,
            last_updated_by=employee,
        )
        qc.save()

        lines = []
        for idx, grn_line in enumerate(
            grn.line_items
            .select_related('po_line_item__item', 'item')
            .order_by('line_no'),
            start=1,
        ):
            received = grn_line.received_quantity or _ZERO
            lines.append(QCInspectionLine(
                qc=qc,
                line_no=idx,
                grn_line=grn_line,
                # `resolved_item` picks po_line_item.item or the line's own `item`
                # depending on the source; a general-items line has no PO line.
                item=grn_line.resolved_item,
                received_quantity=received,
                inspected_quantity=received,
                accepted_quantity=received,
                rejected_quantity=_ZERO,
                disposition=QCLineDisposition.ACCEPT,
                created_by=employee,
                last_updated_by=employee,
            ))
        for line in lines:
            line.save()

        return qc

    @transaction.atomic
    def ensure_draft_for_grn(self, grn, employee):
        """
        The DRAFT QC for this GRN, creating and seeding it if there isn't one.

        Returns ``(qc, created)``. Bulk upload of inspection results needs this
        because `create_from_grn` deliberately refuses a second QC: a file may
        carry results for a GRN somebody already opened a DRAFT for on screen, and
        that is the normal case, not an error. Anything past DRAFT is genuinely
        closed to edits and still raises.
        """
        existing = (
            QCInspection.objects
            .filter(grn=grn)
            .exclude(status=QCInspectionStatus.REJECTED)
            .first()
        )
        if existing is None:
            return self.create_from_grn(grn, employee), True
        if existing.status != QCInspectionStatus.DRAFT:
            raise ValidationError(
                f'QC inspection {existing.qc_no} for GRN {grn.grn_no} is '
                f'{existing.get_status_display()} and can no longer be edited.'
            )
        return existing, False

    # ── Record inspection results ─────────────────────────────────────────────

    @transaction.atomic
    def record_line_results(self, qc, payload, employee):
        """
        Apply per-line inspection outcomes to a DRAFT QC.

        Payload:
            inspection_type   (FULL | SAMPLING, optional)
            overall_remarks   (str, optional)
            inspected_by_id   (optional; defaults to `employee`)
            lines: [{line_id, inspected_quantity, accepted_quantity,
                     rejected_quantity, disposition, defect_reason,
                     price_adjustment, remarks}]

        Only the keys actually present on a line are written, so a caller can
        update one field without restating the rest. Returns the number of lines
        touched; raises `ValidationError` — the quantity and disposition rules
        themselves live in `QCInspectionLine.clean`, which `save` invokes.
        """
        if qc.status != QCInspectionStatus.DRAFT:
            raise ValidationError(
                f'Only DRAFT QC inspections can be edited. '
                f'Status: {qc.get_status_display()}.'
            )

        lines_data = payload.get('lines') or []
        if not lines_data:
            raise ValidationError('Inspection data for at least one line is required.')

        for entry in lines_data:
            line_id = entry.get('line_id')
            try:
                line = QCInspectionLine.objects.get(pk=line_id, qc=qc)
            except (QCInspectionLine.DoesNotExist, ValueError, TypeError):
                raise ValidationError(
                    f'Line {line_id} was not found in QC inspection {qc.qc_no}.'
                )

            for field, target in (
                ('inspected_quantity', 'inspected_quantity'),
                ('accepted_quantity', 'accepted_quantity'),
                ('rejected_quantity', 'rejected_quantity'),
                ('price_adjustment', 'price_adjustment'),
            ):
                if field in entry:
                    setattr(line, target, Decimal(str(entry[field] or 0)))
            if entry.get('disposition'):
                line.disposition = entry['disposition']
            if 'defect_reason' in entry:
                line.defect_reason = entry['defect_reason']
            if 'remarks' in entry:
                line.remarks = entry['remarks']
            line.last_updated_by = employee
            line.save()

        updates = {'last_updated_by': employee}
        if payload.get('inspection_type'):
            updates['inspection_type'] = payload['inspection_type']
        if 'overall_remarks' in payload:
            updates['overall_remarks'] = payload['overall_remarks']
        inspected_by_id = payload.get('inspected_by_id')
        updates['inspected_by'] = (
            EmployeeModelSnapshot.objects.filter(pk=inspected_by_id).first()
            if inspected_by_id else employee
        )
        QCInspection.objects.filter(pk=qc.pk).update(**updates)

        return len(lines_data)

    # ── Submit for signatory approval ─────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, qc, employee):
        """DRAFT → PENDING_APPROVAL. Creates ERPSignatoryApproval (same pattern as GRN)."""
        if qc.status != QCInspectionStatus.DRAFT:
            raise ValidationError(
                f'QC inspection must be in DRAFT before submitting for approval. '
                f'Current status: {qc.get_status_display()}.'
            )
        if not qc.line_items.exists():
            raise ValidationError('QC inspection must have at least one line item.')

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        QCInspection.objects.filter(pk=qc.pk).update(
            status=QCInspectionStatus.PENDING_APPROVAL,
            inspected_by_id=qc.inspected_by_id or (employee.pk if employee else None),
            inspected_at=qc.inspected_at or timezone.now(),
            last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(qc)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'QC Inspection Approval Required: {qc.qc_no}'
        description = f'QC Inspection {qc.qc_no} for GRN {qc.grn.grn_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(qc.pk),
        ).exists()

        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(qc)
            ERPSignatoryApproval.notify_current_layer(qc, title, description, model_name)
        else:
            # The inspection's own company: a multi-company submitter must not route it through their home chain.
            try:
                engine = ERPSignatoryEngine.objects.get(task_content_type=content_type, company=qc.company,
                    is_active=True, location__isnull=True)
            except ERPSignatoryEngine.DoesNotExist:
                raise ValidationError(
                    'Signatory settings are not configured for QC Inspection in this company. '
                    'Please configure them in System Manager before submitting.'
                )
            ERPSignatoryApproval.create_approvals_for_task(qc, engine, {})

    # ── Signatory callbacks ───────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        qc = QCInspection.objects.select_related(
            'grn__purchase_order__supplier',
            'grn__purchase_order__purchaser',
            'grn__warehouse',
            'inspected_by', 'created_by',
        ).prefetch_related(
            'line_items__grn_line__po_line_item__item__sub_category__category',
        ).get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(qc)
        approver_employee = final_approver.action_by if final_approver else None

        service = QCInspectionService()
        service._execute_disposition_cascade(qc, approver_employee)

        QCInspectionService._notify_inspector(
            qc,
            title=f'QC Inspection {qc.qc_no} Approved',
            description=f'QC Inspection {qc.qc_no} for GRN {qc.grn.grn_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        qc = QCInspection.objects.select_related(
            'inspected_by', 'created_by', 'grn',
        ).get(pk=task_object_id)
        QCInspection.objects.filter(pk=qc.pk).update(
            status=QCInspectionStatus.REJECTED,
            rejected_at=timezone.now(),
        )
        logger.info('QC Inspection %s rejected via signatory workflow.', qc.qc_no)

        QCInspectionService._notify_inspector(
            qc,
            title=f'QC Inspection {qc.qc_no} Rejected',
            description=f'QC Inspection {qc.qc_no} for GRN {qc.grn.grn_no} has been rejected. Please review and resubmit.',
        )

    @staticmethod
    def _notify_inspector(qc: QCInspection, title: str, description: str):
        notified_by = qc.inspected_by or qc.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('QC Inspection')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=qc.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        qc = QCInspection.objects.get(pk=task_object_id)
        return qc.status.lower()

    # ── Disposition cascade ───────────────────────────────────────────────────

    def _execute_disposition_cascade(self, qc, approver_employee):
        """Atomic execution of all QC disposition side-effects after signatory approval."""
        self._validate_disposition_preconditions(qc)

        return_lines = []
        scrap_lines = []
        price_adjustment_lines = []
        for line in qc.line_items.select_related(
            'grn_line__po_line_item__item__sub_category__category',
        ).all():
            accepted = line.accepted_quantity or _ZERO
            rejected = line.rejected_quantity or _ZERO

            # Accepted (and conditionally-accepted) goods are released to AVAILABLE
            if accepted > _ZERO:
                self._stock_service.release_to_available(line, accepted, approver_employee)

            # Rejected goods are dispositioned per line.disposition. Stock stays in
            # quarantine until the resulting Debit Note is approved.
            if rejected > _ZERO:
                if line.disposition == QCLineDisposition.REJECT_RETURN:
                    return_lines.append(line)
                elif line.disposition == QCLineDisposition.REJECT_SCRAP:
                    scrap_lines.append(line)

            if line.disposition == QCLineDisposition.CONDITIONAL and (line.price_adjustment or _ZERO) > _ZERO:
                price_adjustment_lines.append(line)

        # Spawn the supplier Debit Notes (DRAFT) — each posts on its own approval.
        if return_lines or scrap_lines or price_adjustment_lines:
            from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
            dn_service = DebitNoteService()
            if return_lines:
                dn_service.create_for_qc_returns(qc, return_lines, approver_employee)
            if scrap_lines:
                dn_service.create_for_qc_scrap(qc, scrap_lines, approver_employee)
            if price_adjustment_lines:
                dn_service.create_for_qc_price_adjustments(qc, price_adjustment_lines, approver_employee)

        QCInspection.objects.filter(pk=qc.pk).update(
            status=QCInspectionStatus.APPROVED,
            approved_by=approver_employee,
            approved_at=timezone.now(),
        )

        logger.info('QC Inspection %s approved and dispositioned.', qc.qc_no)

    def _validate_disposition_preconditions(self, qc):
        errors = []
        if qc.grn.is_reversed:
            errors.append(f'GRN {qc.grn.grn_no} has been reversed; cannot disposition QC.')
        for line in qc.line_items.all():
            accepted = line.accepted_quantity or _ZERO
            rejected = line.rejected_quantity or _ZERO
            if accepted + rejected > (line.received_quantity or _ZERO):
                errors.append(
                    f'Line {line.line_no}: accepted + rejected exceeds received quantity.'
                )
        if errors:
            raise ValidationError(errors)
