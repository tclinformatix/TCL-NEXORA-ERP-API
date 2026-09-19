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


class TestPaymentChequeIsNetOfAit(BankTreasuryBase):
    """A cheque pays the supplier the payment's net amount: the withheld AIT goes to the tax
    authority, so the cheque, the bank credit and the bank transaction must all say amount − AIT."""

    def setUp(self):
        self.svc = ChequeService()
        self.payments = PaymentService()

    def _payment(self, bill, **extra):
        return self.payments.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.CHEQUE,
            'amount': '10000.000', 'withheld_ait': '500.000', 'ait_account': str(self.ait_payable.pk),
            'payment_date': TODAY.isoformat(),
            'allocations': [{'vendor_bill': str(bill.pk), 'allocated_amount': '10000.000'}], **extra,
        }, self.employee)

    def _cheque(self, amount, number):
        return TestChequeClearingSources._cheque(self, amount, number)

    def test_a_cheque_written_from_the_book_is_for_the_net_amount(self):
        payment = self._payment(self.make_bill("10000.000"), cheque_book=str(self.cheque_book.pk),
                                cheque_project=str(self.project.pk))
        self.assertEqual(payment.net_amount, Decimal("9500.000"))
        self.assertEqual(payment.cheque.amount, Decimal("9500.000"))

        self.payments.submit(payment, self.employee)
        self.payments.approve(payment, self.employee2)
        self.payments.release(payment, self.employee2)
        self.payments.post(payment, self.employee2)
        payment.refresh_from_db()
        self.assertEqual(payment.bank_transaction.amount, Decimal("9500.000"))
        self.assertEqual(payment.journal_entry.lines.get(account=self.bank_cash).credit, Decimal("9500.000"))

        cheque = payment.cheque
        cheque.refresh_from_db()
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertEqual(self.gl_balance(), Decimal("-9500.000"))

    def test_changing_the_ait_on_a_draft_rewrites_the_unissued_cheque(self):
        payment = self._payment(self.make_bill("10000.000"), cheque_book=str(self.cheque_book.pk),
                                cheque_project=str(self.project.pk))
        self.payments.update_payment(payment, {'withheld_ait': '1000.000'}, self.employee)
        payment.cheque.refresh_from_db()
        self.assertEqual(payment.cheque.amount, Decimal("9000.000"))

    def test_a_picked_draft_cheque_is_brought_to_the_net_amount(self):
        cheque = self._cheque("10000.000", "CHQ-NET-1")
        payment = self._payment(self.make_bill("10000.000"), cheque=str(cheque.pk))
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("9500.000"))
        self.assertEqual(str(payment.cheque_id), str(cheque.pk))

    def test_an_issued_cheque_for_the_gross_amount_is_refused(self):
        cheque = self._cheque("10000.000", "CHQ-NET-2")
        self.svc.issue(cheque, user_name="test")
        with self.assertRaisesMessage(ValidationError, 'this payment pays 9500.000'):
            self._payment(self.make_bill("10000.000"), cheque=str(cheque.pk))

    def test_a_net_amount_a_cheque_cannot_carry_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'at most 2 decimals'):
            self._payment(self.make_bill("10000.000"), withheld_ait='500.005')

    def test_ait_cannot_swallow_the_whole_payment(self):
        with self.assertRaisesMessage(ValidationError, 'less than the payment amount'):
            self._payment(self.make_bill("10000.000"), withheld_ait='10000.000')
