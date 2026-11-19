from decimal import Decimal

from accounting.receipt_management.models import Receipt, ReceiptType, ReceiptStatus
from accounting.receipt_management.utils.receipt_service import ReceiptService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestReceipt(BankTreasuryBase):

    def setUp(self):
        self.svc = ReceiptService()

    def _customer_receipt(self, amount, allocations=None, rtype=ReceiptType.CUSTOMER):
        return self.svc.create_receipt({
            'receipt_type': rtype,
            'payer_subsidiary_entity': str(self.customer_entity.pk),
            'bank_account': str(self.bank_account.pk),
            'amount': amount,
            'receipt_date': TODAY.isoformat(),
            'allocations': allocations or [],
        }, self.employee)

    def _run_to_posted(self, receipt):
        self.svc.submit(receipt, self.employee)
        self.svc.approve(receipt, self.employee2)
        self.svc.post(receipt, self.employee2)

    def test_customer_collection_full(self):
        r = self._customer_receipt("5000.000", [
            {'reference': 'INV-1', 'allocated_amount': '5000.000'}])
        self._run_to_posted(r)
        r.refresh_from_db()
        self.assertEqual(r.status, ReceiptStatus.POSTED)
        self.assertEqual(self.gl_balance(), Decimal("5000.000"))
        self.assertEqual(r.unapplied_amount, Decimal("0.000"))

    def test_overpayment_goes_to_advance(self):
        r = self._customer_receipt("8000.000", [
            {'reference': 'INV-1', 'allocated_amount': '5000.000'}])
        self._run_to_posted(r)
        # bank +8000; AR credited 5000; advance credited 3000
        self.assertEqual(self.gl_balance(), Decimal("8000.000"))
        lines = r.journal_entry.lines.all()
        self.assertEqual(lines.count(), 3)

    def test_advance_collection(self):
        r = self._customer_receipt("2000.000", rtype=ReceiptType.ADVANCE)
        self._run_to_posted(r)
        self.assertEqual(self.gl_balance(), Decimal("2000.000"))

    def test_security_deposit(self):
        r = self._customer_receipt("3000.000", rtype=ReceiptType.SECURITY_DEPOSIT)
        self._run_to_posted(r)
        self.assertEqual(self.gl_balance(), Decimal("3000.000"))

    def test_reverse_restores_balance(self):
        r = self._customer_receipt("5000.000", [{'allocated_amount': '5000.000'}])
        self._run_to_posted(r)
        self.svc.reverse(r, TODAY, "error", self.employee2)
        r.refresh_from_db()
        self.assertEqual(r.status, ReceiptStatus.REVERSED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

    def test_unapplied_amount_derived(self):
        r = self._customer_receipt("5000.000", [{'allocated_amount': '2000.000'}])
        self.assertEqual(r.unapplied_amount, Decimal("3000.000"))

    def test_serializers_name_payer_and_bank(self):
        """The register and the detail page show who paid and which bank, not a blank."""
        from accounting.receipt_management.serializers.receipt_serializers import (
            ReceiptDetailSerializer, ReceiptListSerializer)
        r = self._customer_receipt("5000.000")
        listed = ReceiptListSerializer(r).data
        detail = ReceiptDetailSerializer(r).data
        expected = self.customer_entity.display_name or self.customer_entity.code
        self.assertEqual(listed['payer_display'], expected)
        self.assertEqual(detail['payer_display'], expected)
        self.assertEqual(detail['bank_account_number'], self.bank_account.account_number)
        self.assertTrue(detail['bank_account_name'])
        self.assertIsNone(detail['cost_center_name'])
        self.assertIsNone(detail['ar_account_name'])


class TestReceiptIsSubmitterFlag(BankTreasuryBase):
    """The detail serializer tells the UI whether the caller is the maker (maker-checker refuses their approval)."""

    def setUp(self):
        self.svc = ReceiptService()

    def _flag(self, receipt, acting):
        from unittest import mock
        from types import SimpleNamespace
        from accounting.receipt_management.serializers.receipt_serializers import ReceiptDetailSerializer
        request = SimpleNamespace(user=None)
        with mock.patch('accounting.bank_management.utils.request_context.get_acting_employee', return_value=acting), \
                mock.patch('system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.get_signatory_details', return_value={}), \
                mock.patch('system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.get_signatory_history', return_value={}):
            return ReceiptDetailSerializer(receipt, context={'request': request}).data['is_submitter']

    def test_flag_follows_the_submitter(self):
        r = self.svc.create_receipt({
            'receipt_type': ReceiptType.ADVANCE, 'payer_subsidiary_entity': str(self.customer_entity.pk),
            'bank_account': str(self.bank_account.pk), 'amount': '100.000',
            'receipt_date': TODAY.isoformat(), 'allocations': [],
        }, self.employee)
        self.assertFalse(self._flag(r, self.employee))   # nobody has submitted yet
        self.svc.submit(r, self.employee)
        r.refresh_from_db()
        self.assertTrue(self._flag(r, self.employee))    # the maker
        self.assertFalse(self._flag(r, self.employee2))  # a different checker
        self.assertFalse(self._flag(r, None))            # unresolved caller
