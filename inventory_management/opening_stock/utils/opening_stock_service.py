"""
Opening Stock Service
=====================
Orchestrates the opening-stock lifecycle and the load cascade on approval.
Mirrors MaterialIssueService (signatory-driven, GL-posting).
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst


from inventory_management import stock_adjustment
from inventory_management.opening_stock.models import OpeningStock, OpeningStockStatus
from inventory_management.opening_stock.utils.opening_stock_stock_service import (
    OpeningStockStockService,
)
from inventory_management.opening_stock.utils.opening_stock_journal_service import (
    OpeningStockJournalPostingService,
)
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

NOTIFICATION_LINK_DICT = {
    'Opening Stock': 'inventory-management/opening-stock/{id}?company_id={company_id}'
}



class OpeningStockService:

    def __init__(self):
        self._stock_service = OpeningStockStockService()
        self._journal_service = OpeningStockJournalPostingService()

    @transaction.atomic
    def submit_for_approval(self, opening, employee):
        if opening.status != OpeningStockStatus.DRAFT:
            raise ValidationError(
                f'Opening stock must be in DRAFT before submitting for approval. '
                f'Current status: {opening.get_status_display()}.')
        if not opening.line_items.filter(quantity__gt=0).exists():
            raise ValidationError('Opening stock must have at least one line with quantity > 0.')
        if not opening.cost_center_id:
            raise ValidationError('A cost center is required before submitting for approval.')
        if not opening.equity_account_id:
            raise ValidationError('An opening-balance equity account is required before approval.')

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        OpeningStock.objects.filter(pk=opening.pk).update(
            status=OpeningStockStatus.PENDING_APPROVAL, last_updated_by=employee)

        content_type = ContentType.objects.get_for_model(opening)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Opening Stock Approval Required: {opening.opening_no}'
        description = f'Opening Stock {opening.opening_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(opening.pk)).exists()
        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(opening)
            ERPSignatoryApproval.notify_current_layer(opening, title, description, model_name)
        else:
            company_ref_id = opening.company.reference_id if opening.company_id else None
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type, company__reference_id=company_ref_id,
                is_active=True, location__isnull=True)
            ERPSignatoryApproval.create_approvals_for_task(opening, engine, {})

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        opening = OpeningStock.objects.select_related(
            'company', 'warehouse', 'cost_center', 'equity_account',
        ).prefetch_related('line_items__item__sub_category__category').get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(opening)
        approver_employee = final_approver.action_by if final_approver else None
        OpeningStockService()._execute_opening_cascade(opening, approver_employee)
        OpeningStockService._notify(
            opening,
            title=f'Opening Stock {opening.opening_no} Approved',
            description=f'Opening Stock {opening.opening_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        opening = OpeningStock.objects.get(pk=task_object_id)
        OpeningStock.objects.filter(pk=opening.pk).update(
            status=OpeningStockStatus.REJECTED, rejected_at=timezone.now())
        logger.info('Opening Stock %s rejected via signatory workflow.', opening.opening_no)
        OpeningStockService._notify(
            opening,
            title=f'Opening Stock {opening.opening_no} Rejected',
            description=f'Opening Stock {opening.opening_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        opening = OpeningStock.objects.get(pk=task_object_id)
        return opening.status.lower()

    def _execute_opening_cascade(self, opening, approver_employee):
        if opening.status not in [OpeningStockStatus.PENDING_APPROVAL,OpeningStockStatus.REJECTED]:
            raise ValidationError(
                f'Opening stock {opening.opening_no} is not pending approval or rejected status'
                f'(status: {opening.get_status_display()}).')
        if opening.is_reversed:
            raise ValidationError(f'Opening stock {opening.opening_no} has been reversed.')

        total = self._stock_service.post_opening(opening, employee=approver_employee)
        journal_entry, _ = self._journal_service.post_opening_journal(opening)
        self._stock_service.link_journal_to_ledger_entries(opening, journal_entry)

        OpeningStock.objects.filter(pk=opening.pk).update(
            status=OpeningStockStatus.APPROVED,
            approved_by=approver_employee, approved_at=timezone.now(),
            journal_entry=journal_entry, opening_value_base=total,
            last_updated_by=approver_employee)
        logger.info('Opening Stock %s approved (value %s).', opening.opening_no, total)

    @transaction.atomic
    def reverse(self, opening, reversed_by, reason):
        if opening.status != OpeningStockStatus.APPROVED:
            raise ValidationError(
                f'Only an APPROVED opening stock can be reversed '
                f'(status: {opening.get_status_display()}).')
        if opening.is_reversed:
            raise ValidationError(f'Opening stock {opening.opening_no} is already reversed.')

        self._stock_service.post_reversal(opening, employee=reversed_by)
        if opening.journal_entry_id:
            from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
            # Posted → reversing entry; still awaiting approval → withdrawn and archived.
            reverse_or_void_voucher(
                opening.journal_entry, timezone.now().date(),
                f'Reversal of Opening Stock {opening.opening_no}: {reason}',
                employee=reversed_by)
        OpeningStock.objects.filter(pk=opening.pk).update(
            is_reversed=True, last_updated_by=reversed_by)
        logger.info('Opening Stock %s reversed: %s', opening.opening_no, reason)

    @staticmethod
    def _notify(opening_stock: OpeningStock, title: str, description: str):
        notified_by = opening_stock.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Opening Stock')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=opening_stock.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })
