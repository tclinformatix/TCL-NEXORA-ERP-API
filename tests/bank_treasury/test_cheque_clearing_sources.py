"""
Clearing an outgoing cheque whose bank movement belongs to another document.

The legacy two-stage clear (Dr Outstanding Cheques / Cr Bank) is only for cheques issued before
the direct-method cutover. A cheque paid through a Payment, or issued against a payroll
disbursement voucher, already had Bank credited by that document — clearing it must post
nothing, and must wait until that document is actually posted.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankTransaction
from accounting.cheque_management.models import ChequeDirection, ChequeLeafStatus, ChequeStatus
from accounting.cheque_management.utils.cheque_posting_service import ChequePostingService
from accounting.cheque_management.utils.cheque_service import ChequeService
from accounting.models import JournalEntry
from accounting.payment_management.models import PaymentMethod, PaymentType
from accounting.payment_management.utils.payment_service import PaymentService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestChequeClearingSources(BankTreasuryBase):

    def setUp(self):
        self.svc = ChequeService()

    def _cheque(self, amount, number):
        leaf = self.cheque_book.leaves.filter(status=ChequeLeafStatus.AVAILABLE).first()
        return self.svc.create_cheque({
            'direction': ChequeDirection.ISSUED, 'company': str(self.company.pk),
            'project': str(self.project.pk), 'cost_center': str(self.cost_center.pk),
            'account': str(self.ap.pk), 'subsidiary_entity': str(self.supplier_entity.pk),
            'journal_type': str(self.cheque_journal.pk), 'bank_account': str(self.bank_account.pk),
            'cheque_book': str(self.cheque_book.pk), 'cheque_leaf': str(leaf.pk),
            'cheque_number': number, 'amount': amount, 'cheque_date': TODAY.isoformat()})

    def _external_voucher(self, cheque, amount):
        """What payroll writes for a cheque disbursement: Dr control / Cr Bank, no bank txn."""
        return ChequePostingService()._build_and_post(cheque, [
            {'account': self.ap, 'debit': Decimal(amount), 'cost_center': self.cost_center},
            {'account': self.bank_cash, 'credit': Decimal(amount), 'cost_center': self.cost_center},
        ], "Payroll disbursement", "PAYROLL")

    def test_payroll_cheque_clears_status_only(self):
        cheque = self._cheque("1500.000", "CHQ-PR-1")
        entry = self._external_voucher(cheque, "1500.000")
        self.svc.issue_against_external_entry(cheque, entry)
        self.assertFalse(BankTransaction.objects.filter(source_object_id=str(cheque.pk)).exists())
        self.assertEqual(self.gl_balance(), Decimal("-1500.000"))

        entries = JournalEntry.objects.count()
        # The legacy clearing account is configured in this fixture: the old code would have
        # used it and credited Bank a second time.
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertIsNone(cheque.clearing_journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), entries)
        self.assertEqual(self.gl_balance(), Decimal("-1500.000"))

    def test_payroll_cheque_waits_for_its_voucher_to_post(self):
        cheque = self._cheque("800.000", "CHQ-PR-2")
        entry = self._external_voucher(cheque, "800.000")
        self.svc.issue_against_external_entry(cheque, entry)
        JournalEntry.objects.filter(pk=entry.pk).update(status='SUBMITTED')

        with self.assertRaisesMessage(ValidationError, 'not posted'):
            self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)

    def test_payment_cheque_waits_for_the_payment_to_post(self):
        bill = self.make_bill("6000.000")
        cheque = self._cheque("6000.000", "CHQ-PAY-2")
        payments = PaymentService()
        payment = payments.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.CHEQUE,
            'cheque': str(cheque.pk), 'amount': '6000.000', 'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '6000.000'}],
        }, self.employee)
        payments.submit(payment, self.employee)
        payments.approve(payment, self.employee2)
        payments.release(payment, self.employee2)   # cheque ISSUED, payment not posted yet
        cheque.refresh_from_db()

        entries = JournalEntry.objects.count()
        with self.assertRaisesMessage(ValidationError, 'Post the payment first'):
            self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)
        self.assertEqual(JournalEntry.objects.count(), entries)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

        payments.post(payment, self.employee2)
        cheque.refresh_from_db()
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertEqual(self.gl_balance(), Decimal("-6000.000"))
