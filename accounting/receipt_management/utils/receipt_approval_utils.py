"""
Signatory-approval hooks for Receipt — mirrors PaymentApprovalUtils.

When the company has an ERPSignatoryEngine for Receipt, submitting a receipt starts that chain and the engine
drives SUBMITTED -> APPROVED (``post_approval_logic``); a rejection reverts it to DRAFT. Without an engine the
receipt keeps the maker-checker approve/reject in ``ReceiptService``. Dispatched from
``ERPSignatoryApprovalUtils``. Notifications are best-effort and never roll back a decision.
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from sync_consumer.utils import HRMServiceClient
from system_manager.signatory_layer.models import ERPSignatoryApproval

from accounting.receipt_management.models import Receipt, ReceiptStatus, ReceiptStatusHistory

logger = logging.getLogger(__name__)

LINK = 'accounting/receipt-management/{id}'


class ReceiptApprovalUtils:

    hrm_server = HRMServiceClient()

    @staticmethod
    def get_main_status(receipt_id):
        return Receipt.objects.get(pk=receipt_id).status

    @staticmethod
    @transaction.atomic
    def post_approval_logic(receipt_id):
        """All layers approved -> the receipt is APPROVED and can be posted."""
        receipt = Receipt.objects.select_for_update().get(pk=receipt_id)
        final = ERPSignatoryApproval.get_final_approver(receipt)
        receipt.status = ReceiptStatus.APPROVED
        if final and final.action_by:
            receipt.approved_by = final.action_by
        receipt.save(update_fields=['status', 'approved_by'])
        ReceiptStatusHistory.objects.create(receipt=receipt, from_status=ReceiptStatus.SUBMITTED,
                                            to_status=ReceiptStatus.APPROVED, action_note='Approved by signatories',
                                            acted_by=receipt.approved_by)
        ReceiptApprovalUtils._notify(receipt, approved=True)

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(receipt_id):
        """A layer rejected -> back to DRAFT for correction and resubmission."""
        receipt = Receipt.objects.select_for_update().get(pk=receipt_id)
        rejected = ERPSignatoryApproval.objects.filter(
            task_content_type=ContentType.objects.get_for_model(receipt), task_object_id=str(receipt_id),
            status='Rejected').order_by('-sequence').first()
        receipt.status = ReceiptStatus.DRAFT
        if rejected and getattr(rejected, 'comments', ''):
            receipt.rejection_reason = rejected.comments
        receipt.save(update_fields=['status', 'rejection_reason'])
        ReceiptStatusHistory.objects.create(receipt=receipt, from_status=ReceiptStatus.SUBMITTED,
                                            to_status=ReceiptStatus.DRAFT,
                                            action_note=receipt.rejection_reason or 'Rejected by a signatory')
        ReceiptApprovalUtils._notify(receipt, approved=False)

    @staticmethod
    def _notify(receipt, approved):
        try:
            if not receipt.submitted_by:
                return
            word = 'Approved' if approved else 'Rejected'
            ReceiptApprovalUtils.hrm_server.post('sync_provider/send-notification/', {
                'employee_id': receipt.submitted_by.employee_id,
                'company_id': receipt.submitted_by.company_reference_id,
                'link': LINK.format(id=receipt.pk), 'title': f'Receipt {receipt.receipt_no} {word}.',
                'description': (f'Receipt {receipt.receipt_no} has been approved.' if approved
                                else f'Receipt {receipt.receipt_no} was rejected and reverted to Draft.'),
            })
        except Exception as exc:  # noqa: BLE001 — notifications must not break the lifecycle
            logger.warning('Receipt %s notification skipped: %s', getattr(receipt, 'pk', '?'), exc)
