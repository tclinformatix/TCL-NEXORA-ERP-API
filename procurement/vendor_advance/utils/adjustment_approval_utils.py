"""
Signatory-approval hooks for VendorAdjustment — mirrors PaymentApprovalUtils.

When every layer approves, the adjustment moves to APPROVED (Accounts then posts it). A rejection
sends it back to DRAFT so the maker can fix and resubmit. Dispatched from
ERPSignatoryApprovalUtils' post-approval / post-rejection / main-status switches.
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from system_manager.signatory_layer.models import ERPSignatoryApproval

from procurement.vendor_advance.models import VendorAdjustment, AdjustmentStatus, VendorAdjustmentStatusHistory

logger = logging.getLogger(__name__)


class VendorAdjustmentApprovalUtils:

    @staticmethod
    def get_main_status(adjustment_id):
        return VendorAdjustment.objects.get(pk=adjustment_id).status

    @staticmethod
    @transaction.atomic
    def post_approval_logic(adjustment_id):
        adjustment = VendorAdjustment.objects.select_for_update().get(pk=adjustment_id)
        final_approver = ERPSignatoryApproval.get_final_approver(adjustment)
        frm = adjustment.status
        adjustment.status = AdjustmentStatus.APPROVED
        if final_approver and final_approver.action_by:
            adjustment.approved_by = final_approver.action_by
        adjustment.save(update_fields=['status', 'approved_by'])
        VendorAdjustmentStatusHistory.objects.create(
            adjustment=adjustment, from_status=frm, to_status=AdjustmentStatus.APPROVED,
            action_note='Approved through the signatory chain', acted_by=adjustment.approved_by)

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(adjustment_id):
        adjustment = VendorAdjustment.objects.select_for_update().get(pk=adjustment_id)
        content_type = ContentType.objects.get_for_model(adjustment)
        rejected = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(adjustment_id), status='Rejected',
        ).order_by('-sequence').first()
        frm = adjustment.status
        adjustment.status = AdjustmentStatus.DRAFT
        if rejected and getattr(rejected, 'comments', ''):
            adjustment.rejection_reason = rejected.comments
        adjustment.save(update_fields=['status', 'rejection_reason'])
        VendorAdjustmentStatusHistory.objects.create(
            adjustment=adjustment, from_status=frm, to_status=AdjustmentStatus.DRAFT,
            action_note=adjustment.rejection_reason or 'Rejected through the signatory chain; back to draft')
