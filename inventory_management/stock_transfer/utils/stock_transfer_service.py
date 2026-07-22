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
            )
            ERPSignatoryApproval.create_approvals_for_task(transfer, engine, {})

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
        if transfer.journal_entry_id and transfer.journal_entry.status == 'POSTED':
            from accounting.journal.posting_engine import PostingEngine
            PostingEngine().reverse_entry(
                transfer.journal_entry,
                reversal_date=timezone.now().date(),
                reason=f'Reversal of stock transfer {transfer.transfer_no}: {reason}',
            )

        StockTransfer.objects.filter(pk=transfer.pk).update(
            is_reversed=True,
            last_updated_by=reversed_by,
        )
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
