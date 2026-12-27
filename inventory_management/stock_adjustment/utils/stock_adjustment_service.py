"""
Stock Adjustment Service
========================
Orchestrates the stock-adjustment lifecycle and the write-on/off cascade that runs on
approval. Mirrors MaterialIssueService (signatory-driven, GL-posting).

  submit_for_approval()  → DRAFT → PENDING_APPROVAL (creates ERPSignatoryApproval)
  post_approval_logic()  → static signatory callback → _execute_adjustment_cascade()
  post_rejection_logic() → static signatory callback → REJECTED
  get_main_status()      → static
  reverse()              → undo stock + GL atomically
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst


from inventory_management.stock_adjustment.models import (
    StockAdjustment, StockAdjustmentStatus, AdjustmentDirection,
    LOSS_REASONS, GAIN_REASONS,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_stock_service import (
    StockAdjustmentStockService,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_journal_service import (
    StockAdjustmentJournalPostingService,
)
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

NOTIFICATION_LINK_DICT = {
    'Stock Adjustment': 'inventory-management/stock-adjustment/{id}?company_id={company_id}'
}

class StockAdjustmentService:

    def __init__(self):
        self._stock_service = StockAdjustmentStockService()
        self._journal_service = StockAdjustmentJournalPostingService()

    @transaction.atomic
    def submit_for_approval(self, adjustment, employee):
        if adjustment.status != StockAdjustmentStatus.DRAFT:
            raise ValidationError(
                f'Stock adjustment must be in DRAFT before submitting for approval. '
                f'Current status: {adjustment.get_status_display()}.'
            )
        if not adjustment.line_items.filter(quantity__gt=0).exists():
            raise ValidationError('Stock adjustment must have at least one line with quantity > 0.')
        if not adjustment.cost_center_id:
            raise ValidationError('A cost center is required before submitting for approval.')
        self._validate_reason_direction(adjustment)

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.PENDING_APPROVAL, last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(adjustment)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Stock Adjustment Approval Required: {adjustment.adjustment_no}'
        description = f'Stock Adjustment {adjustment.adjustment_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(adjustment.pk),
        ).exists()
        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(adjustment)
            ERPSignatoryApproval.notify_current_layer(adjustment, title, description, model_name)
        else:
            company_ref_id = adjustment.company.reference_id if adjustment.company_id else None
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type, company__reference_id=company_ref_id,
                is_active=True, location__isnull=True,
            )
            ERPSignatoryApproval.create_approvals_for_task(adjustment, engine, {})

    @staticmethod
    def _validate_reason_direction(adjustment):
        """
        A loss reason (theft, damage, expiry, …) may only take stock OUT, and FOUND_STOCK
        may only bring it IN — a single document that both writes stock off as "stolen" and
        writes other stock on is not a defensible record, and it would post both legs of the
        journal to the same loss account. COUNT_VARIANCE / REVALUATION / OTHER are exempt:
        a physical count legitimately produces overs and shorts together.

        Runs at submit (not in Model.clean) because the header row is saved before its lines
        exist, so clean() cannot see directions.
        """
        directions = set(
            adjustment.line_items.values_list('direction', flat=True).distinct()
        )
        reason_label = adjustment.get_reason_code_display()

        if adjustment.reason_code in LOSS_REASONS and AdjustmentDirection.IN in directions:
            raise ValidationError(
                f'A loss adjustment ("{reason_label}") cannot write stock on. Remove the '
                f'write-on (IN) lines, or move them to a separate adjustment with a '
                f'reason of "Found / Unrecorded Stock" or "Physical Count Variance".'
            )
        if adjustment.reason_code in GAIN_REASONS and AdjustmentDirection.OUT in directions:
            raise ValidationError(
                f'A stock-gain adjustment ("{reason_label}") cannot write stock off. Remove '
                f'the write-off (OUT) lines, or move them to a separate adjustment with the '
                f'reason that explains the loss.'
            )

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        adjustment = StockAdjustment.objects.select_related(
            'company', 'warehouse', 'cost_center',
        ).prefetch_related('line_items__item__sub_category__category').get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(adjustment)
        approver_employee = final_approver.action_by if final_approver else None

        StockAdjustmentService()._execute_adjustment_cascade(adjustment, approver_employee)
        StockAdjustmentService._notify(
            adjustment,
            title=f'Stock Adjustment {adjustment.adjustment_no} Approved',
            description=f'Stock Adjustment {adjustment.adjustment_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        adjustment = StockAdjustment.objects.get(pk=task_object_id)
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.REJECTED, rejected_at=timezone.now(),
        )
        logger.info('Stock Adjustment %s rejected via signatory workflow.', adjustment.adjustment_no)
        StockAdjustmentService._notify(
            adjustment,
            title=f'Stock Adjustment {adjustment.adjustment_no} Rejected',
            description=f'Stock Adjustment {adjustment.adjustment_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        adjustment = StockAdjustment.objects.get(pk=task_object_id)
        return adjustment.status.lower()

    def _execute_adjustment_cascade(self, adjustment, approver_employee):
        if adjustment.status != StockAdjustmentStatus.PENDING_APPROVAL:
            raise ValidationError(
                f'Stock adjustment {adjustment.adjustment_no} is not pending approval '
                f'(status: {adjustment.get_status_display()}).'
            )
        if adjustment.is_reversed:
            raise ValidationError(f'Stock adjustment {adjustment.adjustment_no} has been reversed.')

        # A. Stock write-on / write-off (sets per-line unit_cost / total_cost)
        self._stock_service.post_adjustment(adjustment, employee=approver_employee)

        # B. GL journal (Dr/Cr against adjustment_account)
        journal_entry, net_value = self._journal_service.post_adjustment_journal(adjustment)
        self._stock_service.link_journal_to_ledger_entries(adjustment, journal_entry)

        # C. Finalize
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.APPROVED,
            approved_by=approver_employee, approved_at=timezone.now(),
            journal_entry=journal_entry, adjustment_value_base=net_value,
            last_updated_by=approver_employee,
        )
        logger.info('Stock Adjustment %s approved (net value %s).', adjustment.adjustment_no, net_value)

    @transaction.atomic
    def reverse(self, adjustment, reversed_by, reason):
        if adjustment.status != StockAdjustmentStatus.APPROVED:
            raise ValidationError(
                f'Only an APPROVED stock adjustment can be reversed '
                f'(status: {adjustment.get_status_display()}).'
            )
        if adjustment.is_reversed:
            raise ValidationError(f'Stock adjustment {adjustment.adjustment_no} is already reversed.')

        self._stock_service.post_reversal(adjustment, employee=reversed_by)
        if adjustment.journal_entry_id:
            from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
            # Posted → reversing entry; still awaiting approval → withdrawn and archived.
            reverse_or_void_voucher(
                adjustment.journal_entry, timezone.now().date(),
                f'Reversal of Stock Adjustment {adjustment.adjustment_no}: {reason}',
                employee=reversed_by,
            )
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            is_reversed=True, last_updated_by=reversed_by,
        )
        logger.info('Stock Adjustment %s reversed: %s', adjustment.adjustment_no, reason)

    @staticmethod
    def _notify(stock_adjustment: StockAdjustment, title: str, description: str):
        notified_by = stock_adjustment.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Stock Adjustment')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=stock_adjustment.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })
