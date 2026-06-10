from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.cheque_management.models import (
    Cheque, ChequeDirection, ChequeStatus, ChequeLeafStatus,
)
from accounting.cheque_management.utils.cheque_service import ChequeService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestChequeOutgoing(BankTreasuryBase):

    def setUp(self):
        self.svc = ChequeService()

    def _make(self, amount="2000.000", pdc=False, number="CHQ-OUT-1"):
        leaf = self.cheque_book.leaves.filter(status=ChequeLeafStatus.AVAILABLE).first()
        return self.svc.create_cheque({
            'direction': ChequeDirection.ISSUED, 'company': str(self.company.pk),
            'project': str(self.project.pk), 'cost_center': str(self.cost_center.pk),
            'account': str(self.ap.pk), 'subsidiary_entity': str(self.supplier_entity.pk),
            'journal_type': str(self.cheque_journal.pk), 'bank_account': str(self.bank_account.pk),
            'cheque_book': str(self.cheque_book.pk), 'cheque_leaf': str(leaf.pk),
            'cheque_number': number, 'amount': amount, 'cheque_date': TODAY.isoformat(),
            'payee_name': 'Supplier', 'is_post_dated': pdc})

    def test_issue_then_clear_two_stage(self):
        cheque = self._make("2000.000")
        self.svc.issue(cheque)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)
        self.assertIsNotNone(cheque.posted_journal_id_id)      # stage-1 posted
        self.assertEqual(self.gl_balance(), Decimal("0.000"))  # bank not yet moved
        # leaf consumed
        self.assertEqual(cheque.cheque_leaf.status, ChequeLeafStatus.USED)
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertIsNotNone(cheque.clearing_journal_entry_id)
        self.assertEqual(self.gl_balance(), Decimal("-2000.000"))  # bank moves on clear

    def test_pdc_defers_posting(self):
        cheque = self._make("1000.000", pdc=True, number="CHQ-PDC-1")
        self.svc.issue(cheque)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.posted_journal_id_id)  # PDC: no GL at issue
        self.svc.post_due_pdc(cheque)
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.posted_journal_id_id)

    def test_bounce_reverses_stage1(self):
        cheque = self._make("1500.000", number="CHQ-BNC-1")
        self.svc.issue(cheque)
        self.svc.present(cheque)
        self.svc.bounce(cheque, note="NSF")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.BOUNCED)
        # stage-1 reversed -> clearing nets to zero (no net GL)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

    def test_cannot_clear_then_bounce(self):
        cheque = self._make(number="CHQ-CB-1")
        self.svc.issue(cheque)
        self.svc.clear(cheque)
        with self.assertRaises(ValidationError):
            self.svc.bounce(cheque)


class TestChequeIncoming(BankTreasuryBase):

    def setUp(self):
        self.svc = ChequeService()

    def _make(self, amount="3000.000", number="CHQ-IN-1"):
        return self.svc.create_cheque({
            'direction': ChequeDirection.RECEIVED, 'company': str(self.company.pk),
            'project': str(self.project.pk), 'cost_center': str(self.cost_center.pk),
            'account': str(self.ar.pk), 'subsidiary_entity': str(self.customer_entity.pk),
            'journal_type': str(self.cheque_journal.pk), 'bank_account': str(self.bank_account.pk),
            'cheque_number': number, 'amount': amount, 'cheque_date': TODAY.isoformat(),
            'drawer_name': 'Customer'})

    def test_receive_deposit_clear(self):
        cheque = self._make("3000.000")
        self.assertEqual(cheque.status, ChequeStatus.RECEIVED)
        self.svc.receive_post(cheque)        # Dr cheques-in-hand / Cr AR
        self.assertEqual(self.gl_balance(), Decimal("0.000"))  # bank not yet moved
        self.svc.deposit(cheque)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.DEPOSITED)
        self.svc.clear(cheque, clear_date=TODAY)  # Dr Bank / Cr cheques-in-hand
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertEqual(self.gl_balance(), Decimal("3000.000"))

    def test_incoming_bounce_reverses(self):
        cheque = self._make("2500.000", number="CHQ-IN-BNC")
        self.svc.receive_post(cheque)
        self.svc.bounce(cheque, note="Returned")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.BOUNCED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
