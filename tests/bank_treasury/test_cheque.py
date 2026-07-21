from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry
from accounting.bank_management.models import BankTransaction, BankTransactionStatus
from accounting.cheque_management.models import (
    Cheque, ChequeDirection, ChequeStatus, ChequeLeafStatus,
)
from accounting.cheque_management.utils.cheque_service import ChequeService
from accounting.cheque_management.utils.cheque_posting_service import ChequePostingService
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

    def test_issue_then_clear_direct(self):
        """Direct method: Bank is credited at issue; clearing posts NO GL entry."""
        cheque = self._make("2000.000")
        self.svc.issue(cheque)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)
        self.assertIsNotNone(cheque.posted_journal_id_id)          # stage-1 posted at issue
        self.assertEqual(self.gl_balance(), Decimal("-2000.000"))  # bank moves at issue
        self.assertEqual(cheque.cheque_leaf.status, ChequeLeafStatus.USED)
        # a POSTED cash-leg bank transaction exists for the reconciliation module to match
        txn = BankTransaction.objects.get(source_object_id=str(cheque.pk))
        self.assertEqual(txn.status, BankTransactionStatus.POSTED)
        # clearing is status-only: no new journal entry, no stage-2 link, balance unchanged
        je_before = JournalEntry.objects.count()
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertIsNone(cheque.clearing_journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), je_before)
        self.assertEqual(self.gl_balance(), Decimal("-2000.000"))

    def test_grandfathered_clear_uses_legacy_two_stage(self):
        """A cheque issued under the OLD two-stage model (stage-1 credited the clearing
        account, no bank leg) still clears via Dr Clearing / Cr Bank."""
        poster = ChequePostingService()
        cheque = self._make("1200.000", number="CHQ-OLD-1")
        cheque.status = ChequeStatus.ISSUED
        cheque.save(update_fields=['status'])
        # Simulate the legacy stage-1 entry: Dr AP / Cr Outstanding-Cheques, and NO bank txn.
        entry = poster._build_and_post(cheque, [
            {'account': self.ap, 'debit': Decimal("1200.000"), 'cost_center': self.cost_center},
            {'account': self.outstanding_cheques, 'credit': Decimal("1200.000"),
             'cost_center': self.cost_center},
        ], "Legacy cheque issue", "CHQISS")
        cheque.posted_journal_id = entry
        cheque.save(update_fields=['posted_journal_id'])
        self.assertEqual(self.gl_balance(), Decimal("0.000"))  # bank untouched under old model
        self.assertFalse(BankTransaction.objects.filter(source_object_id=str(cheque.pk)).exists())
        # Clear -> legacy path posts the stage-2 entry moving the clearing balance to Bank.
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertIsNotNone(cheque.clearing_journal_entry_id)
        self.assertEqual(self.gl_balance(), Decimal("-1200.000"))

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
        self.assertEqual(self.gl_balance(), Decimal("-1500.000"))  # bank moved at issue
        self.svc.present(cheque)
        self.svc.bounce(cheque, note="NSF")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.BOUNCED)
        # stage-1 reversed -> bank restored, and the issue-time bank txn is stamped REVERSED
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
        txn = BankTransaction.objects.get(source_object_id=str(cheque.pk))
        self.assertEqual(txn.status, BankTransactionStatus.REVERSED)

    def test_cannot_clear_then_bounce(self):
        cheque = self._make(number="CHQ-CB-1")
        self.svc.issue(cheque)
        self.svc.clear(cheque)
        with self.assertRaises(ValidationError):
            self.svc.bounce(cheque)

    def test_unclear_direct_posts_no_gl(self):
        """Un-clearing a direct-method cheque is status-only: Bank moved at issue and the
        cheque is outstanding again, so the issue-time bank leg must stay POSTED."""
        cheque = self._make("2000.000", number="CHQ-UNC-1")
        self.svc.issue(cheque)
        self.svc.present(cheque)
        self.svc.clear(cheque, clear_date=TODAY)
        je_before = JournalEntry.objects.count()
        self.svc.unclear(cheque, reason="Cleared by mistake")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.PRESENTED)  # was presented before clearing
        self.assertIsNone(cheque.cleared_date)
        self.assertEqual(JournalEntry.objects.count(), je_before)
        self.assertEqual(self.gl_balance(), Decimal("-2000.000"))
        txn = BankTransaction.objects.get(source_object_id=str(cheque.pk))
        self.assertEqual(txn.status, BankTransactionStatus.POSTED)
        # un-clear then bounce is the supported route out of a wrongly-cleared cheque
        self.svc.bounce(cheque, note="NSF")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.BOUNCED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

    def test_unclear_requires_cleared_status(self):
        cheque = self._make(number="CHQ-UNC-2")
        self.svc.issue(cheque)
        with self.assertRaises(ValidationError):
            self.svc.unclear(cheque)

    def test_unclear_grandfathered_reverses_stage2(self):
        poster = ChequePostingService()
        cheque = self._make("1200.000", number="CHQ-OLD-2")
        cheque.status = ChequeStatus.ISSUED
        cheque.save(update_fields=['status'])
        entry = poster._build_and_post(cheque, [
            {'account': self.ap, 'debit': Decimal("1200.000"), 'cost_center': self.cost_center},
            {'account': self.outstanding_cheques, 'credit': Decimal("1200.000"),
             'cost_center': self.cost_center},
        ], "Legacy cheque issue", "CHQISS")
        cheque.posted_journal_id = entry
        cheque.save(update_fields=['posted_journal_id'])
        self.svc.clear(cheque, clear_date=TODAY)
        self.assertEqual(self.gl_balance(), Decimal("-1200.000"))
        # Un-clear reverses the stage-2 entry and releases the link so it can clear again.
        self.svc.unclear(cheque, reason="Wrong cheque marked cleared")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.ISSUED)
        self.assertIsNone(cheque.clearing_journal_entry_id)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
        self.svc.clear(cheque, clear_date=TODAY)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.CLEARED)
        self.assertEqual(self.gl_balance(), Decimal("-1200.000"))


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

    def test_unclear_incoming_reverses_stage2(self):
        cheque = self._make("3000.000", number="CHQ-IN-UNC")
        self.svc.receive_post(cheque)
        self.svc.deposit(cheque)
        self.svc.clear(cheque, clear_date=TODAY)
        self.assertEqual(self.gl_balance(), Decimal("3000.000"))
        self.svc.unclear(cheque, reason="Bank never credited")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.DEPOSITED)
        self.assertIsNone(cheque.clearing_journal_entry_id)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
        txn = BankTransaction.objects.get(source_object_id=str(cheque.pk))
        self.assertEqual(txn.status, BankTransactionStatus.REVERSED)

    def test_incoming_bounce_reverses(self):
        cheque = self._make("2500.000", number="CHQ-IN-BNC")
        self.svc.receive_post(cheque)
        self.svc.bounce(cheque, note="Returned")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, ChequeStatus.BOUNCED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))
