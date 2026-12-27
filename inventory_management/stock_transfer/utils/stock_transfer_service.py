"""
Stock Transfer Service
======================
Orchestrates the inter-warehouse transfer lifecycle and the stock-move cascade that
runs on approval. Mirrors GRNApprovalService / MaterialIssueService (signatory-driven),
but has no GL leg — an intra-company transfer leaves the inventory account total
unchanged, only shifting the per-warehouse subledger.

  submit_for_approval()  → DRAFT → PENDING_APPROVAL (creates ERPSignatoryApproval)
  post_approval_logic()  → static signatory callback → _execute_transfer_cascade()
  post_rejection_logic() → static signatory callback → REJECTED
  get_main_status()      → static, current status for the signatory layer
  reverse()              → restore stock atomically
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from inventory_management.stock_transfer.models import (
    StockTransfer, StockTransferStatus,
)
from inventory_management.stock_transfer.utils.stock_transfer_stock_service import (
    StockTransferStockService,
)
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

NOTIFICATION_LINK_DICT = {
    'Stock Transfer': 'inventory-management/stock-transfer/{id}?company_id={company_id}'
}


class StockTransferService:

    def __init__(self):
        self._stock_service = StockTransferStockService()

    @transaction.atomic
    def submit_for_approval(self, transfer, employee):
        if transfer.status != StockTransferStatus.DRAFT:
            raise ValidationError(
                f'Stock transfer must be in DRAFT before submitting for approval. '
                f'Current status: {transfer.get_status_display()}.'
            )
        if not transfer.line_items.filter(quantity__gt=0).exists():
            raise ValidationError('Stock transfer must have at least one line with quantity > 0.')
        if transfer.source_warehouse_id == transfer.destination_warehouse_id:
            raise ValidationError('Source and destination warehouses must be different.')

        # Demand governance: a transfer INTO a project warehouse must fulfil an approved
        # requisition for that project (so project budget/consumption has a demand thread).
        self._validate_requisition_governance(transfer)

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        StockTransfer.objects.filter(pk=transfer.pk).update(
            status=StockTransferStatus.PENDING_APPROVAL,
            last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(transfer)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Stock Transfer Approval Required: {transfer.transfer_no}'
        description = f'Stock Transfer {transfer.transfer_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type,
            task_object_id=str(transfer.pk),
        ).exists()

        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(transfer)
            ERPSignatoryApproval.notify_current_layer(transfer, title, description, model_name)
        else:
            company_ref_id = transfer.company.reference_id if transfer.company_id else None
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type,
                company__reference_id=company_ref_id,
                is_active=True, location__isnull=True,
            )
            ERPSignatoryApproval.create_approvals_for_task(transfer, engine, {})

    def _validate_requisition_governance(self, transfer):
        """
        When the destination warehouse belongs to a project, the transfer must fulfil an
        APPROVED (or already-RECIEVED) requisition whose declared route and project match,
        and every line must deliver against a requisition line of that requisition with
        remaining transfer headroom. Non-project destinations need no requisition.
        """
        dest = transfer.destination_warehouse
        if not getattr(dest, 'project_id', None):
            return  # central/yard/transit store — no project demand to govern.

        requisition = transfer.requisition
        if requisition is None:
            raise ValidationError(
                f'Destination warehouse "{getattr(dest, "name", dest.pk)}" belongs to a '
                f'project, so the transfer must reference an approved requisition of that '
                f'project. Create the transfer from a requisition, or link one.'
            )
        if requisition.requisition_status not in ('APPROVED', 'RECIEVED'):
            raise ValidationError(
                f'Requisition {requisition.requisition_no} must be APPROVED to fulfil a '
                f'transfer (current status: {requisition.get_requisition_status_display()}).'
            )
        if requisition.project_id != dest.project_id:
            raise ValidationError(
                f'Requisition {requisition.requisition_no} belongs to a different project '
                f'than the destination warehouse.'
            )
        if requisition.to_store_id != transfer.destination_warehouse_id:
            raise ValidationError(
                f'Requisition {requisition.requisition_no} is for a different receiving '
                f'store than this transfer\'s destination warehouse.'
            )
        if not requisition.from_store_id:
            raise ValidationError(
                f"Requisition {requisition.requisition_no} has no From store — its items are "
                f"purchased from a vendor, so it can't be fulfilled by a stock transfer."
            )
        if requisition.from_store_id != transfer.source_warehouse_id:
            raise ValidationError(
                f'Requisition {requisition.requisition_no} issues from a different source '
                f'store than this transfer\'s source warehouse.'
            )

        # Every line must fulfil a requisition line of THIS requisition, item-matching, and
        # the per-requisition-line cumulative transfer must stay within remaining headroom.
        committed = {}
        for line in transfer.line_items.select_related('requisition_line', 'item').all():
            if (line.quantity or _ZERO) <= _ZERO:
                continue
            req_line = line.requisition_line
            if req_line is None or req_line.requisition_id != requisition.pk:
                raise ValidationError(
                    f'Line {line.line_no} ({getattr(line.item, "name", "item")}) is not '
                    f'linked to a line of requisition {requisition.requisition_no}.'
                )
            if req_line.requisition_item_id != line.item_id:
                raise ValidationError(
                    f'Line {line.line_no}: item does not match its requisition line.'
                )
            committed[req_line.pk] = committed.get(req_line.pk, _ZERO) + (line.quantity or _ZERO)
            pending = req_line.get_pending_transfer_quantity()
            if committed[req_line.pk] > pending:
                raise ValidationError(
                    f'Requisition line {req_line.line_no} '
                    f'({getattr(req_line.requisition_item, "name", "item")}): total transfer '
                    f'{committed[req_line.pk]} exceeds the remaining quantity of {pending}.'
                )

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        transfer = StockTransfer.objects.select_related(
            'company', 'source_warehouse', 'destination_warehouse',
        ).prefetch_related('line_items__item').get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(transfer)
        approver_employee = final_approver.action_by if final_approver else None

        service = StockTransferService()
        service._execute_transfer_cascade(transfer, approver_employee)
        StockTransferService._notify(
            transfer,
            title=f'Stock Transfer {transfer.transfer_no} Approved',
            description=f'Stock Transfer {transfer.transfer_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        transfer = StockTransfer.objects.get(pk=task_object_id)
        StockTransfer.objects.filter(pk=transfer.pk).update(
            status=StockTransferStatus.REJECTED,
            rejected_at=timezone.now(),
        )
        logger.info('Stock Transfer %s rejected via signatory workflow.', transfer.transfer_no)
        StockTransferService._notify(
            transfer,
            title=f'Stock Transfer {transfer.transfer_no} Rejected',
            description=f'Stock Transfer {transfer.transfer_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        transfer = StockTransfer.objects.get(pk=task_object_id)
        return transfer.status.lower()

    def _execute_transfer_cascade(self, transfer, approver_employee):
        if transfer.status != StockTransferStatus.PENDING_APPROVAL:
            raise ValidationError(
                f'Stock transfer {transfer.transfer_no} is not pending approval '
                f'(status: {transfer.get_status_display()}).'
            )
        if transfer.is_reversed:
            raise ValidationError(f'Stock transfer {transfer.transfer_no} has been reversed.')

        total_value = self._stock_service.post_transfer(transfer, employee=approver_employee)

        # Post the warehouse-reclassification voucher (Dr Inventory·dest / Cr Inventory·source).
        # Net GL is zero; the value shifts in the per-warehouse sub-ledger.
        from inventory_management.stock_transfer.utils.stock_transfer_journal_service import (
            StockTransferJournalPostingService,
        )
        entry, _ = StockTransferJournalPostingService().post_transfer_journal(transfer)

        StockTransfer.objects.filter(pk=transfer.pk).update(
            status=StockTransferStatus.APPROVED,
            approved_by=approver_employee,
            approved_at=timezone.now(),
            transfer_value_base=total_value,
            journal_entry=entry,
            last_updated_by=approver_employee,
        )

        # Reflect delivery onto the demand requisition (transferred_quantity / transfer_status;
        # rolls the requisition to RECIEVED when fully delivered). Fulfilment only — no
        # budget/WIP posting here (that stays at Material Issue consumption).
        #
        # MUST run after the status update above: the service recomputes each requisition line
        # from its source documents and only APPROVED, unreversed transfers count, so running
        # it while this transfer is still PENDING_APPROVAL would omit its own quantity. Still
        # inside the same atomic block.
        from inventory_management.stock_transfer.utils.stock_transfer_requisition_service import (
            StockTransferRequisitionService,
        )
        StockTransferRequisitionService().apply_transfer(transfer, employee=approver_employee)

        logger.info('Stock Transfer %s approved (value %s).', transfer.transfer_no, total_value)

    @transaction.atomic
    def reverse(self, transfer, reversed_by, reason):
        if transfer.status != StockTransferStatus.APPROVED:
            raise ValidationError(
                f'Only an APPROVED stock transfer can be reversed '
                f'(status: {transfer.get_status_display()}).'
            )
        if transfer.is_reversed:
            raise ValidationError(f'Stock transfer {transfer.transfer_no} is already reversed.')

        self._stock_service.post_reversal(transfer, employee=reversed_by)

        # Reverse the reclassification voucher so the warehouse sub-ledger nets out
        # (reverse_entry carries the warehouse tags over onto the reversing lines).
        # An unposted voucher is withdrawn from approval and archived instead.
        if transfer.journal_entry_id:
            from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
            reverse_or_void_voucher(
                transfer.journal_entry, timezone.now().date(),
                f'Reversal of stock transfer {transfer.transfer_no}: {reason}',
                employee=reversed_by,
            )

        StockTransfer.objects.filter(pk=transfer.pk).update(
            is_reversed=True,
            last_updated_by=reversed_by,
        )

        # Undo the requisition delivery fulfilment (transferred_quantity drops back, and the
        # requisition reverts from RECIEVED to APPROVED if it re-opens).
        #
        # MUST run after the is_reversed update above — the recompute excludes reversed
        # transfers, so it has to see the flag already set.
        from inventory_management.stock_transfer.utils.stock_transfer_requisition_service import (
            StockTransferRequisitionService,
        )
        StockTransferRequisitionService().reverse_transfer(transfer, employee=reversed_by)

        logger.info('Stock Transfer %s reversed: %s', transfer.transfer_no, reason)

    @staticmethod
    def _notify(stock_transfer: StockTransfer, title: str, description: str):
        notified_by = stock_transfer.transferred_by or stock_transfer.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Stock Transfer')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=stock_transfer.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })
