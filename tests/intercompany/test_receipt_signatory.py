"""Receipts under a signatory chain (parity with payments): the chain drives approval; without one, maker-checker."""
from unittest.mock import MagicMock, patch

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from accounting.receipt_management.models import ReceiptStatus
from accounting.receipt_management.utils.receipt_service import ReceiptService
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine, ERPSignatoryLayer

from tests.intercompany.test_reports import ICReportBase


class ReceiptSignatoryTests(ICReportBase):

    def draft(self):
        receipt = self.seller_receipt('1000')
        receipt.status = ReceiptStatus.DRAFT
        receipt.save(update_fields=['status'])
        return receipt

    def engine(self, active=True):
        from accounting.receipt_management.models import Receipt
        engine = ERPSignatoryEngine.objects.create(
            company=self.s.company, task_content_type=ContentType.objects.get_for_model(Receipt), name='Receipts',
            is_active=active)
        ERPSignatoryLayer.objects.create(engine=engine, layer_number=1, name='1').signatories.add(self.s.approver)
        return engine

    def submit_with_chain(self, receipt):
        """Submit through a request; the generic utils create the chain like the API would."""
        def create(utils_self, payload):
            engine = ERPSignatoryEngine.objects.get(pk=payload['signatory_engine_id'])
            ERPSignatoryApproval.create_approvals_for_task(receipt, engine, {})
        with patch.object(ERPSignatoryApprovalUtils, '__init__', lambda self, request: None), \
                patch.object(ERPSignatoryApprovalUtils, 'create_approvals_for_task', create):
            return ReceiptService().submit(receipt, self.s.employee, request=MagicMock())

    def test_without_an_engine_maker_checker_still_applies(self):
        svc = ReceiptService()
        receipt = svc.submit(self.draft(), self.s.employee, request=MagicMock())
        self.assertFalse(svc._has_signatory_chain(receipt))
        with self.assertRaises(ValidationError):
            svc.approve(receipt, self.s.employee)                      # maker cannot check
        self.assertEqual(svc.approve(receipt, self.s.approver).status, ReceiptStatus.APPROVED)

    def test_an_inactive_engine_is_ignored(self):
        self.engine(active=False)
        receipt = self.submit_with_chain(self.draft())
        self.assertFalse(ReceiptService._has_signatory_chain(receipt))

    def test_engine_drives_approval_and_rejection(self):
        from accounting.receipt_management.models import Receipt
        self.engine()
        receipt = self.submit_with_chain(self.draft())
        self.assertTrue(ReceiptService._has_signatory_chain(receipt))
        with self.assertRaises(ValidationError):
            ReceiptService().approve(receipt, self.s.approver)         # only through the chain now
        with self.assertRaises(ValidationError):
            ReceiptService().reject(receipt, 'no', self.s.approver)

        ct = ContentType.objects.get_for_model(Receipt)
        self.assertEqual(ERPSignatoryApprovalUtils.get_main_status(ct, receipt.pk), ReceiptStatus.SUBMITTED)
        ERPSignatoryApprovalUtils.post_signatory_reject_business_logic(ct, receipt.pk)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, ReceiptStatus.DRAFT)

        receipt.status = ReceiptStatus.SUBMITTED
        receipt.save(update_fields=['status'])
        ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(ct, receipt.pk)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, ReceiptStatus.APPROVED)
        self.assertEqual(receipt.status_history.first().action_note, 'Approved by signatories')

    def test_detail_serializer_carries_the_chain(self):
        from accounting.receipt_management.serializers.receipt_serializers import ReceiptDetailSerializer
        data = ReceiptDetailSerializer(self.draft()).data
        self.assertEqual((data['signatory_details'], data['signatory_history']), ({}, {}))
