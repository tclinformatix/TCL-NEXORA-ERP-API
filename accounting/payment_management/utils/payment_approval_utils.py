"""
Signatory-approval hooks for Payment — mirrors JournalEntryUtils.

The dynamic signatory engine (system_manager.signatory_layer) drives the
SUBMITTED -> APPROVED transition. When every layer approves,
`post_approval_logic` advances the payment to APPROVED; a rejection reverts it to
DRAFT so the maker can fix and resubmit. These hooks are dispatched from
`ERPSignatoryApprovalUtils.post_signatory_approval_business_logic` /
`post_signatory_reject_business_logic` / `get_main_status`.

Notifications are best-effort: an infra failure must never roll back a committed
approval decision on a financial document.
"""
import logging

from django.db import transaction
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from sync_consumer.utils import HRMServiceClient
from system_manager.signatory_layer.models import ERPSignatoryApproval

from accounting.payment_management.models import Payment, PaymentStatus

logger = logging.getLogger(__name__)

# Keyed by the model's verbose_name (capfirst) — points at the SPA detail route.
NOTIFICATION_LINK_DICT = {
    'Payment': 'accounting/payment-management/{id}',
}


class PaymentApprovalUtils:
    """Post-signatory hooks for Payment (registered in the ERPSignatoryApprovalUtils dispatchers)."""

    hrm_server = HRMServiceClient()

    @staticmethod
    def get_main_status(payment_id):
        return Payment.objects.get(pk=payment_id).status

    @staticmethod
    @transaction.atomic
    def post_approval_logic(payment_id):
        """All layers approved -> advance the payment to APPROVED."""
        payment = Payment.objects.select_related('company').get(pk=payment_id)
        final_approver = ERPSignatoryApproval.get_final_approver(payment)
        payment.status = PaymentStatus.APPROVED
        if final_approver and final_approver.action_by:
            payment.approved_by = final_approver.action_by
        payment.save(update_fields=['status', 'approved_by'])
        PaymentApprovalUtils._notify(payment, approved=True)

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(payment_id):
        """A layer rejected -> revert the payment to DRAFT for correction + resubmission."""
        payment = Payment.objects.get(pk=payment_id)
        content_type = ContentType.objects.get_for_model(payment)
        rejected = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(payment_id), status='Rejected',
        ).order_by('-sequence').first()
        payment.status = PaymentStatus.DRAFT
        if rejected and getattr(rejected, 'comments', ''):
            payment.rejection_reason = rejected.comments
        payment.save(update_fields=['status', 'rejection_reason'])
        PaymentApprovalUtils._notify(payment, approved=False)

    # ── notifications (best-effort) ──────────────────────────────────────────
    @staticmethod
    def _notify(payment, approved):
        """Notify the submitter + every signatory. Never raises."""
        try:
            content_type = ContentType.objects.get_for_model(payment)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            path_template = NOTIFICATION_LINK_DICT.get(model_name)
            if not path_template:
                return
            link = path_template.format(id=payment.pk)
            title = f"Payment {payment.payment_no} {'Approved' if approved else 'Rejected'}."
            description = (
                f"Payment {payment.payment_no} has been approved."
                if approved else
                f"Payment {payment.payment_no} was rejected and reverted to Draft."
            )

            people = []
            if payment.submitted_by:
                people.append(payment.submitted_by)
            for approval in ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(payment.pk),
            ).prefetch_related('role_approvers'):
                approver = approval.role_approvers.first()
                if approver:
                    people.append(approver)

            seen = set()
            for person in people:
                if not person or person.employee_id in seen:
                    continue
                seen.add(person.employee_id)
                PaymentApprovalUtils.hrm_server.post('sync_provider/send-notification/', {
                    'employee_id': person.employee_id,
                    'company_id': person.company_reference_id,
                    'link': link, 'title': title, 'description': description,
                })
        except Exception as exc:  # noqa: BLE001 — notifications must not break the lifecycle
            logger.warning("Payment %s notification skipped: %s", getattr(payment, 'pk', '?'), exc)
