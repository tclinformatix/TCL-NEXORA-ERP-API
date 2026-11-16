"""
GRN Approval Service
=====================
Orchestrates the full GRN approval cascade atomically:
  A. Stock ledger entries + warehouse balance update
  B. Automatic GL journal (Dr Inventory / Cr AP)
  C. PO fulfillment counters update + PO status transition
  D. PurchasePayableRecord creation
  E. GRN status + audit fields update

Also handles GRN reversal (undoes all of the above with traceability preserved).

Signatory integration:
  - submit_for_approval()   → DRAFT → PENDING_APPROVAL (creates ERPSignatoryApproval)
  - post_approval_logic()   → static, called by signatory engine on full approval
  - post_rejection_logic()  → static, called by signatory engine on rejection
"""

import logging
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
    GRNStockPostingService,
)
from inventory_management.manage_material_recieve.utils.grn_journal_posting_service import (
    GRNJournalPostingService,
)
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

NOTIFICATION_LINK_DICT = {
    'Goods Receipt Note': 'inventory-management/manage-meterials-received/{id}?company_id={company_id}',
}

_ZERO = Decimal('0')
_THREE = Decimal('0.001')

# Valid PO statuses that allow a GRN to be created
_RECEIVABLE_PO_STATUSES = {'APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED'}


class GRNApprovalService:

    def __init__(self):
        self._stock_service = GRNStockPostingService()
        self._journal_service = GRNJournalPostingService()

    # ── Submit for signatory approval ─────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, grn, employee):
        """
        Transition DRAFT → PENDING_APPROVAL.
        Creates ERPSignatoryApproval records (same pattern as PO submit).

        QC inspection no longer precedes GRN approval: approval books the full
        received quantity into quarantine stock, and QC dispositions it afterwards.
        """
        if grn.status != GoodsReceiptNoteStatus.DRAFT:
            raise ValidationError(
                f'GRN must be in DRAFT before submitting for approval. '
                f'Current status: {grn.get_status_display()}.'
            )

        # Must have at least one line with received_quantity > 0
        has_received = grn.line_items.filter(received_quantity__gt=0).exists()
        if not has_received:
            raise ValidationError(
                'GRN must have at least one line item with received quantity > 0 '
                'before submitting for approval.'
            )

        self._validate_requisition_fulfilment(grn)

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        grn.status = GoodsReceiptNoteStatus.PENDING_APPROVAL
        grn.last_updated_by = employee
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.PENDING_APPROVAL,
            last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(grn)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'GRN Approval Required: {grn.grn_no}'
        description = f'Goods Receipt Note {grn.grn_no} requires approval.'

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(grn.pk),
        ).exists()

        if has_previous_approvals:
            ERPSignatoryApproval.reset_all_approvals(grn)
            ERPSignatoryApproval.notify_current_layer(grn, title, description, model_name)
        else:
            # The chain belongs to the company that owns the receipt, not to whoever
            # submits it: a user with access to several companies would otherwise
            # push another company's receipt through their own company's approvers.
            from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService
            owner = GRNCreationService.resolve_grn_company(grn)
            company_ref_id = owner.reference_id if owner else (employee.company_reference_id if employee else None)
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type,
                company__reference_id=company_ref_id,
            )
            ERPSignatoryApproval.create_approvals_for_task(grn, engine, {})

    # ── Signatory callbacks ───────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        """
        Called by the signatory engine when all approval layers pass.
        Runs the full downstream cascade atomically.
        """
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        grn = GoodsReceiptNote.objects.select_related(
            'purchase_order__supplier',
            'purchase_order__purchaser',
            'purchase_order__purchase_currency',
            'requisition__project__project_type__company',
            'requisition__cost_center',
            'warehouse',
            'created_by',
        ).prefetch_related(
            'line_items__po_line_item__item__sub_category__category',
            'line_items__item__sub_category__category',
            'line_items__requisition_line',
        ).get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(grn)
        approver_employee = final_approver.action_by if final_approver else None

        service = GRNApprovalService()
        service._execute_approval_cascade(grn, approver_employee)

        GRNApprovalService._notify_receiver(
            grn,
            title=f'GRN {grn.grn_no} Approved',
            description=f'Goods Receipt Note {grn.grn_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        """
        Called by the signatory engine when any layer rejects.
        Reverts GRN to REJECTED status.
        """
        grn = GoodsReceiptNote.objects.select_related(
            'purchase_order__purchaser', 'created_by',
        ).get(pk=task_object_id)

        if grn.status == GoodsReceiptNoteStatus.APPROVED:
            GRNApprovalService().reverse(
                grn, reversed_by=None,
                reason='GRN approval overridden to rejection via signatory workflow.',
            )
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.REJECTED,
        )
        logger.info('GRN %s rejected via signatory workflow.', grn.grn_no)
        GRNApprovalService._notify_receiver(
            grn,
            title=f'GRN {grn.grn_no} Rejected',
            description=f'Goods Receipt Note {grn.grn_no} has been rejected. Please review and resubmit.',
        )

    @staticmethod
    def _notify_receiver(grn: GoodsReceiptNote, title: str, description: str):
        purchaser = grn.purchase_order.purchaser if grn.purchase_order_id else None
        notified_by = purchaser or grn.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Goods Receipt Note')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=grn.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        grn = GoodsReceiptNote.objects.get(pk=task_object_id)
        return grn.status.lower()

    # ── Reversal ──────────────────────────────────────────────────────────────

    @transaction.atomic
    def reverse(self, grn, reversed_by, reason):
        """
        Reverse an APPROVED GRN. Original record is preserved (status stays APPROVED,
        is_reversed=True). All downstream effects are fully undone.
        """
        self._validate_reversal_preconditions(grn)

        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteSource

        is_requisition_receipt = grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL

        # A. Reverse stock entries + update balances
        if is_requisition_receipt:
            self._stock_service.post_requisition_receipt_reversal(grn, employee=reversed_by)
        else:
            self._stock_service.post_reversal(grn, employee=reversed_by)

        # B. Undo the voucher. A POSTED voucher gets a reversing entry; one still awaiting
        #    approval (SUBMITTED / rejected back to DRAFT) is withdrawn from the queue and
        #    ARCHIVED — kept for audit, never able to post for a receipt that no longer stands.
        if grn.journal_entry_id:
            from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
            reverse_or_void_voucher(
                grn.journal_entry, timezone.now().date(), f'Reversal of GRN {grn.grn_no}: {reason}',
                employee=reversed_by,
            )

        # C. Revert PO fulfillment counters (PO receipts only)
        if not is_requisition_receipt:
            self._revert_po_fulfillment(grn)

        # D. Update PurchasePayableRecord (PO receipts only — general receipts have none)
        if grn.purchase_payable_id:
            from procurement.purchase_payable.models import PayableStatus
            grn.purchase_payable.status = PayableStatus.REVERSED
            grn.purchase_payable.save(update_fields=['status', 'last_updated_at'])

        # E. Mark original GRN as reversed (status stays APPROVED for audit trail)
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(is_reversed=True)
        grn.is_reversed = True

        # F. Roll back received quantities on the requisition lines (after is_reversed is set,
        #    so the source-based recompute excludes this now-reversed GRN)
        self._sync_requisition_fulfilment(grn)

        logger.info(
            'GRN %s reversed by %s. Reason: %s',
            grn.grn_no,
            getattr(reversed_by, 'employee_id', 'N/A'),
            reason,
        )

    # ── Private cascade execution ─────────────────────────────────────────────

    def _execute_approval_cascade(self, grn, approver_employee):
        """
        Atomic execution of all approval side-effects.
        Called from post_approval_logic() after signatory confirmation.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteSource
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            return self._execute_requisition_receipt_cascade(grn, approver_employee)

        self._validate_approval_preconditions(grn)

        # An employee-settled purchase was paid cash at the counter, so it owes the
        # buyer, not the shops: no GR-IR leg and no payable record. Everything else
        # — costing, stock, PO fulfilment, requisition sync — is identical.
        is_employee_settled = grn.purchase_order.is_employee_settled

        # Cost each line once (PO price − discount share ± item-cost adjustment shares + third-
        # party landed cost) and store the snapshot on the line; stock, voucher, payable and the
        # later vendor bill all read that snapshot, so they can't disagree.
        landed_unit_costs = self._compute_landed_unit_costs(grn)

        # A. Stock ledger + balance update
        ledger_entries = self._stock_service.post_receipt(
            grn, employee=approver_employee, unit_costs=landed_unit_costs,
        )

        # B. GL journal (SUBMITTED → voucher approval queue; attributed to the GRN approver)
        grn.approved_by = approver_employee
        if is_employee_settled:
            journal_entry, grn_value_base = self._journal_service.post_employee_purchase_journal(
                grn, landed_unit_costs
            )
        else:
            journal_entry, grn_value_base = self._journal_service.post_grn_journal(
                grn, landed_unit_costs
            )

        # Link journal entry back to ledger entries
        self._stock_service.link_journal_to_ledger_entries(grn, journal_entry)

        # C. Update PO line received quantities + PO status
        self._update_po_fulfillment(grn)

        # D. Create PurchasePayableRecord (supplier-settled purchases only)
        payable = None
        if not is_employee_settled:
            payable = self._create_payable_record(grn, journal_entry, landed_unit_costs, approver_employee)

        # E. Finalize GRN
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.APPROVED,
            approved_by=approver_employee,
            approved_at=timezone.now(),
            journal_entry=journal_entry,
            purchase_payable=payable,
            grn_value_base=grn_value_base,
        )
        grn.status = GoodsReceiptNoteStatus.APPROVED

        # F. Reflect received quantities onto the requisition lines (after GRN is APPROVED)
        self._sync_requisition_fulfilment(grn)

        # G. Inter-company: a seller invoice waiting for this receipt gets its buyer bill now
        from accounting.intercompany.utils.intercompany_service import on_grn_approved
        on_grn_approved(grn)

        logger.info(
            'GRN %s approved. Value: %s | Journal: %s | Payable: %s',
            grn.grn_no, grn_value_base,
            getattr(journal_entry, 'doc_no', '?'),
            payable.pk if payable is not None else 'n/a (employee-settled)',
        )

    def _execute_requisition_receipt_cascade(self, grn, approver_employee):
        """
        Approval cascade for a REQUISITION_GENERAL receipt: stock straight to AVAILABLE +
        Dr Inventory / Cr adjustment(suspense) voucher. No PO fulfilment, no supplier, no
        payable. Reflects the received quantity onto the requisition's received axis.
        """
        self._validate_requisition_receipt_preconditions(grn)

        # A. Stock ledger + balance update (AVAILABLE)
        self._stock_service.post_requisition_receipt(grn, employee=approver_employee)

        # B. GL journal (Dr Inventory / Cr adjustment suspense)
        journal_entry, grn_value_base = self._journal_service.post_requisition_receipt_journal(grn)

        # Link journal entry back to ledger entries
        self._stock_service.link_journal_to_ledger_entries(grn, journal_entry)

        # C. Finalize GRN (no PO fulfilment, no payable)
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.APPROVED,
            approved_by=approver_employee,
            approved_at=timezone.now(),
            journal_entry=journal_entry,
            grn_value_base=grn_value_base,
        )
        grn.status = GoodsReceiptNoteStatus.APPROVED

        # D. Reflect received quantities onto the requisition lines (after GRN is APPROVED)
        self._sync_requisition_fulfilment(grn)

        logger.info(
            'General-items receipt %s approved. Value: %s | Journal: %s',
            grn.grn_no, grn_value_base, getattr(journal_entry, 'doc_no', '?'),
        )

    def _validate_requisition_receipt_preconditions(self, grn):
        """Prechecks for a general-items requisition receipt."""
        errors = []

        req = grn.requisition
        if req is None:
            errors.append('A requisition is required for a general-items receipt.')
        elif req.requisition_status not in {'APPROVED', 'RECIEVED'}:
            errors.append(
                f'Requisition {getattr(req, "requisition_no", "")} must be APPROVED to '
                f'receive against. Current status: {req.requisition_status}.'
            )

        has_received = False
        for line in grn.line_items.select_related(
            'item__sub_category__category', 'requisition_line',
        ).all():
            received = line.received_quantity or _ZERO
            if received <= _ZERO:
                continue
            has_received = True
            if (line.received_unit_cost or _ZERO) <= _ZERO:
                errors.append(
                    f'Line {line.line_no}: a positive unit cost is required for a '
                    f'general-items receipt.'
                )
            category = line.item.sub_category.category if line.item_id else None
            if category is None or not category.inventory_account_id:
                errors.append(
                    f'Line {line.line_no}: item category has no inventory account set.'
                )
            elif not category.adjustment_account_id:
                errors.append(
                    f'Item category "{category.name}" has no inventory adjustment account set. '
                    'Configure adjustment_account on the category before approving.'
                )

        if not has_received:
            errors.append('Receipt has no line items with received quantity > 0.')

        if errors:
            raise ValidationError(errors)

    def _validate_requisition_fulfilment(self, grn):
        """
        Check the requisition-line invariants this GRN would breach, at submit time.

        The approval cascade ends in ``_sync_requisition_fulfilment`` → ``recompute_for_lines``,
        which re-saves each tagged requisition line and runs ``RequisitionLineItem.clean()``.
        A breach there ("Ordered quantity cannot exceed requisition quantity.") aborts the whole
        cascade after the signatory layer has already approved. Running the same numbers here
        fails the submission instead, while the GRN is still editable.
        """
        from requisition_management.utils.fulfilment_sync import projected_fulfilment_errors

        # requisition line pk → quantity this GRN would add to its received axis.
        # PO receipts reach the requisition line through the PO line; general receipts stamp
        # requisition_line directly — same two paths as _sync_requisition_fulfilment.
        extra_received = {}
        for line in grn.line_items.select_related('po_line_item').all():
            received = line.received_quantity or _ZERO
            if received <= _ZERO:
                continue
            req_line_id = line.requisition_line_id or (
                line.po_line_item.tagged_requisition_line_id if line.po_line_item_id else None
            )
            if not req_line_id:
                continue
            extra_received[req_line_id] = extra_received.get(req_line_id, _ZERO) + received

        if not extra_received:
            return

        errors = projected_fulfilment_errors(extra_received)
        if errors:
            raise ValidationError(errors)

    def _validate_approval_preconditions(self, grn):
        """All-or-nothing prechecks before running the cascade."""
        errors = []

        po = grn.purchase_order
        if po.status not in _RECEIVABLE_PO_STATUSES:
            errors.append(
                f'PO {po.po_no} is in status "{po.get_status_display()}" which does not '
                f'allow goods receipt. PO must be APPROVED, SENT_TO_VENDOR, or PARTIALLY_RECEIVED.'
            )

        has_received = False
        for line in grn.line_items.select_related(
            'po_line_item__item__sub_category__category',
        ).all():
            received = line.received_quantity or _ZERO
            if received <= _ZERO:
                continue
            has_received = True

            # Validate partial receipt ceiling
            po_line = line.po_line_item
            already_received = po_line.received_quantity or _ZERO
            if already_received + received > po_line.ordered_quantity:
                errors.append(
                    f'Line {line.line_no} (item: {po_line.item.name}): '
                    f'Total received ({already_received + received}) would exceed '
                    f'ordered quantity ({po_line.ordered_quantity}).'
                )

            # Validate inventory account is set
            category = po_line.item.sub_category.category
            if not category.inventory_account_id:
                errors.append(
                    f'Item category "{category.name}" has no inventory account set. '
                    'Configure the inventory_account on the category before approving GRNs.'
                )

        if not has_received:
            errors.append('GRN has no line items with received quantity > 0.')

        if po.is_employee_settled:
            errors.extend(self._employee_settlement_errors(grn, po))

        if errors:
            raise ValidationError(errors)

    def _employee_settlement_errors(self, grn, po):
        """Everything the employee voucher needs, checked before stock moves.

        The posting engine would otherwise refuse the voucher for a missing
        account or an untagged sub-ledger line only after the stock ledger had
        already been written.
        """
        from procurement.purchase_payable.models import ProcurementAccountingConfig

        errors = []
        if not po.settlement_employee_id:
            errors.append(
                f'PO {po.po_no} is settled with an employee but names none. '
                'Set the purchasing employee before approving this receipt.'
            )

        config = ProcurementAccountingConfig.objects.filter(company=po.company).first()
        if config is None:
            errors.append(
                'No Procurement Accounting Config found for this company. Configure the '
                'employee purchase account before approving an employee-settled receipt.'
            )
        elif not config.employee_purchase_account_id:
            errors.append(
                'No employee purchase account configured in Procurement Accounting Config. '
                'Set employee_purchase_account before approving an employee-settled receipt.'
            )

        unattributed = [
            line.line_no for line in grn.line_items.select_related('po_line_item').all()
            if (line.received_quantity or _ZERO) > _ZERO and line.po_line_item.challan_id is None
        ]
        if unattributed:
            errors.append(
                'Received line(s) '
                f"{', '.join(str(n) for n in unattributed)} do not belong to any shop bill, "
                'so the credit cannot be attributed.'
            )

        if po.settlement_employee_id:
            from django.core.exceptions import ValidationError as DjangoValidationError
            from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
                get_employee_subsidiary,
            )
            try:
                get_employee_subsidiary(po.company, po.settlement_employee)
            except DjangoValidationError as exc:
                errors.extend(getattr(exc, 'messages', [str(exc)]))
        return errors

    def _validate_reversal_preconditions(self, grn):
        errors = []

        if grn.status != GoodsReceiptNoteStatus.APPROVED:
            errors.append(f'Only APPROVED GRNs can be reversed. Current status: {grn.get_status_display()}.')

        if grn.is_reversed:
            errors.append(f'GRN {grn.grn_no} has already been reversed.')

        # PO-billing/closure guard applies only to PO receipts.
        po = grn.purchase_order
        if po is not None:
            non_reversible = {'FULLY_BILLED', 'CLOSED'}
            if po.status in non_reversible:
                errors.append(
                    f'Cannot reverse GRN: PO {po.po_no} is in {po.get_status_display()} status. '
                    'Reversal is not allowed after billing or closure.'
                )

        if errors:
            raise ValidationError(errors)

    def _compute_landed_unit_costs(self, grn):
        """
        Cost every received line through po_costing, store the snapshot on the line, and
        return {str(grn_line.pk): stock unit cost (base)} for the stock posting.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem
        from procurement.purchase_order.utils.po_costing import grn_line_cost, po_cost_plan

        plan = po_cost_plan(grn.purchase_order)
        costs = {}
        for line in GoodsReceiptNoteLineItem.objects.filter(grn=grn).select_related('po_line_item__item'):
            if (line.received_quantity or _ZERO) <= _ZERO:
                costs[str(line.pk)] = _ZERO
                continue
            snapshot = grn_line_cost(line, grn, plan=plan)
            # .update(): the line is past editing, and save() would re-run clean + header roll-ups.
            GoodsReceiptNoteLineItem.objects.filter(pk=line.pk).update(**snapshot)
            costs[str(line.pk)] = snapshot['stock_unit_cost']
        return costs

    def _update_po_fulfillment(self, grn):
        """
        Increment received_quantity on each PO line and update PO status.
        Uses .update() to avoid triggering full model save signals.
        """
        from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices

        po = grn.purchase_order

        for line in grn.line_items.all():
            received = line.received_quantity or _ZERO
            if received <= _ZERO:
                continue
            PurchaseOrderLineItems.objects.filter(pk=line.po_line_item_id).update(
                received_quantity=line.po_line_item.received_quantity + received
            )

        # Re-fetch all PO lines to determine new PO status
        po_lines = PurchaseOrderLineItems.objects.filter(purchase_order=po)
        all_received = all(
            (line.received_quantity or _ZERO) >= line.ordered_quantity
            for line in po_lines
        )
        any_received = any(
            (line.received_quantity or _ZERO) > _ZERO
            for line in po_lines
        )

        if all_received:
            new_po_status = PurchaseOrderStatusChoices.FULLY_RECEIVED
        elif any_received:
            new_po_status = PurchaseOrderStatusChoices.PARTIALLY_RECEIVED
        else:
            new_po_status = po.status

        if new_po_status != po.status:
            PurchaseOrder.objects.filter(pk=po.pk).update(status=new_po_status)

    def _sync_requisition_fulfilment(self, grn):
        """
        Reflect received quantities onto the tagged requisition lines (received axis).

        Recompute is source-based (sums approved, non-reversed GRN lines), so this MUST be
        called only after the GRN's own status / is_reversed flags are finalized — otherwise
        the triggering GRN would be miscounted.
        """
        from requisition_management.utils.fulfilment_sync import recompute_for_lines
        # PO receipts reach the requisition line through the PO line; general receipts stamp
        # requisition_line directly. Recompute both sets.
        po_req_line_ids = grn.line_items.filter(
            po_line_item__tagged_requisition_line__isnull=False
        ).values_list('po_line_item__tagged_requisition_line_id', flat=True)
        direct_req_line_ids = grn.line_items.filter(
            requisition_line__isnull=False
        ).values_list('requisition_line_id', flat=True)
        recompute_for_lines(set(po_req_line_ids) | set(direct_req_line_ids))

    def _revert_po_fulfillment(self, grn):
        """Decrement received_quantity on PO lines and revert PO status."""
        from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices

        po = grn.purchase_order

        for line in grn.line_items.all():
            received = line.received_quantity or _ZERO
            if received <= _ZERO:
                continue
            po_line = PurchaseOrderLineItems.objects.get(pk=line.po_line_item_id)
            new_received = max(_ZERO, (po_line.received_quantity or _ZERO) - received)
            PurchaseOrderLineItems.objects.filter(pk=po_line.pk).update(
                received_quantity=new_received
            )

        # Recompute PO status after reverting
        po_lines = PurchaseOrderLineItems.objects.filter(purchase_order=po)
        any_received = any(
            (line.received_quantity or _ZERO) > _ZERO
            for line in po_lines
        )

        if any_received:
            new_po_status = PurchaseOrderStatusChoices.PARTIALLY_RECEIVED
        else:
            new_po_status = PurchaseOrderStatusChoices.APPROVED

        PurchaseOrder.objects.filter(pk=po.pk).update(status=new_po_status)

    def _create_payable_record(self, grn, journal_entry, landed_unit_costs, employee):
        """
        Create PurchasePayableRecord + line items. System-created, not user-facing.
        """
        from procurement.purchase_payable.models import (
            PurchasePayableRecord, PurchasePayableLineItem, PayableStatus, ProcurementAccountingConfig,
        )
        from snapshot.models import CompanyModelSnapShot

        po = grn.purchase_order
        purchaser = po.purchaser
        company = CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first() if purchaser else None

        config = ProcurementAccountingConfig.objects.get(company=company)

        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem

        # Fresh rows: the snapshot was written with .update(), so a prefetched relation is stale.
        received_lines = list(
            GoodsReceiptNoteLineItem.objects.filter(grn=grn, received_quantity__gt=0)
            .select_related('po_line_item__item').order_by('line_no')
        )
        figures = {line.pk: self._payable_line_figures(line, po, landed_unit_costs) for line in received_lines}

        def total(key):
            return sum((f[key] for f in figures.values()), _ZERO)

        gross_amount = total('gross')
        landed_cost_amount = total('landed')
        vat_total = total('vat')
        ait_total = total('ait')
        clearing_amount = total('clearing')

        # total_amount = GR-IR clearing + landed (what receipt accrued). Tax is NOT included here.
        total_amount = (clearing_amount + landed_cost_amount).quantize(_THREE, rounding=ROUND_HALF_UP)

        # Determine requisition link (if available through PO chain)
        requisition = None
        if po.requisition_id:
            requisition = po.requisition

        payable = PurchasePayableRecord.objects.create(
            company=company,
            grn=grn,
            purchase_order=po,
            requisition=requisition,
            supplier=po.supplier,
            gross_amount=gross_amount,
            discount_amount=total('discount'),
            adjustment_amount=total('adjustment'),
            clearing_amount=clearing_amount,
            tax_amount=(vat_total + ait_total).quantize(_THREE, rounding=ROUND_HALF_UP),
            landed_cost_amount=landed_cost_amount,
            total_amount=total_amount,
            currency=po.purchase_currency,
            exchange_rate=po.exchange_rate or Decimal('1'),
            total_amount_base=total_amount,
            status=PayableStatus.OUTSTANDING,
            ap_journal_entry=journal_entry,
            ap_account=config.default_ap_account,
            is_system_created=True,
            created_by=employee,
        )

        line_items = []
        for idx, line in enumerate(received_lines, start=1):
            f = figures[line.pk]
            line_items.append(PurchasePayableLineItem(
                payable_record=payable,
                line_no=idx,
                grn_line=line,
                po_line=line.po_line_item,
                item=line.po_line_item.item,
                accepted_quantity=line.received_quantity,
                unit_cost=f['unit_cost'],
                gross_amount=f['gross'],
                discount_amount=f['discount'],
                adjustment_amount=f['adjustment'],
                clearing_amount=f['clearing'],
                tax_amount=(f['vat'] + f['ait']).quantize(_THREE, rounding=ROUND_HALF_UP),
                vat_amount=f['vat'],
                ait_amount=f['ait'],
                landed_cost=f['landed'],
                line_total=(f['clearing'] + f['landed']).quantize(_THREE, rounding=ROUND_HALF_UP),
            ))

        PurchasePayableLineItem.objects.bulk_create(line_items)
        return payable

    @staticmethod
    def _payable_line_figures(line, po, landed_unit_costs):
        """
        Base-currency figures for one payable line. A costed line reads its snapshot; a line
        without one (approved through an older path) keeps the PO-price formula it always had.
        Tax is for visibility only — VAT is recoverable and AIT withheld, neither is capitalised.
        """
        received = line.received_quantity or _ZERO
        po_line = line.po_line_item
        rate = po.exchange_rate or Decimal('1')

        if line.cost_basis:
            gross = (Decimal(line.po_goods_amount or _ZERO) * rate).quantize(_THREE, rounding=ROUND_HALF_UP)
            discount = (Decimal(line.po_discount_amount or _ZERO) * rate).quantize(_THREE, rounding=ROUND_HALF_UP)
            clearing = line.clearing_amount_base or _ZERO
            landed = line.landed_cost_base or _ZERO
            unit_cost = line.stock_unit_cost or _ZERO
            # Whatever remains between the discounted goods value and the clearing is the
            # item-cost adjustment share (plus unit-cost rounding), so the parts add up exactly.
            adjustment = clearing - (gross - discount)
        else:
            unit_cost = landed_unit_costs.get(str(line.pk), _ZERO)
            po_unit_price_base = ((po_line.unit_price or _ZERO) * rate).quantize(_THREE, rounding=ROUND_HALF_UP)
            gross = (received * po_unit_price_base).quantize(_THREE, rounding=ROUND_HALF_UP)
            discount = adjustment = _ZERO
            clearing = gross
            landed = (received * max(_ZERO, unit_cost - po_unit_price_base)).quantize(_THREE, rounding=ROUND_HALF_UP)

        taxable = gross - discount
        vat = (taxable * (po_line.value_added_tax_percentage or _ZERO) / Decimal('100')).quantize(
            _THREE, rounding=ROUND_HALF_UP)
        ait = (taxable * (po_line.advance_income_tax_percentage or _ZERO) / Decimal('100')).quantize(
            _THREE, rounding=ROUND_HALF_UP)
        return {
            'gross': gross, 'discount': discount, 'adjustment': adjustment, 'clearing': clearing,
            'landed': landed, 'vat': vat, 'ait': ait, 'unit_cost': unit_cost,
        }
