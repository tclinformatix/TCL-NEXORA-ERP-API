from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.models import (
    BankTransaction, BankTransactionType, BankTransactionStatus,
)
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestBankTransactionEngine(BankTreasuryBase):

    def setUp(self):
        self.svc = BankTransactionService()

    def _deposit_payload(self, amount="1000.000"):
        return {
            'bank_account': str(self.bank_account.pk),
            'txn_type': BankTransactionType.DEPOSIT,
            'txn_date': TODAY.isoformat(),
            'amount': amount,
            'counterparty_account': str(self.interest_income.pk),
            'narration': 'Cash deposit',
        }

    def test_deposit_posts_and_increases_balance(self):
        txn = self.svc.create_draft(self._deposit_payload("1500.000"), self.employee)
        self.assertEqual(txn.status, BankTransactionStatus.DRAFT)
        self.svc.submit(txn, self.employee)
        self.svc.post(txn, self.employee)
        txn.refresh_from_db()
        self.assertEqual(txn.status, BankTransactionStatus.POSTED)
        self.assertIsNotNone(txn.journal_entry_id)
        self.assertEqual(self.gl_balance(), Decimal("1500.000"))

    def test_withdrawal_decreases_balance(self):
        dep = self.svc.create_draft(self._deposit_payload("2000.000"), self.employee)
        self.svc.submit(dep, self.employee); self.svc.post(dep, self.employee)
        wd = self.svc.create_draft({
            'bank_account': str(self.bank_account.pk), 'txn_type': BankTransactionType.WITHDRAWAL,
            'txn_date': TODAY.isoformat(), 'amount': '500.000',
            'counterparty_account': str(self.bank_charge.pk), 'narration': 'Cash out'},
            self.employee)
        self.svc.submit(wd, self.employee); self.svc.post(wd, self.employee)
        self.assertEqual(self.gl_balance(), Decimal("1500.000"))

    def test_bank_charge_uses_config_account(self):
        txn = self.svc.create_draft({
            'bank_account': str(self.bank_account.pk), 'txn_type': BankTransactionType.BANK_CHARGE,
            'txn_date': TODAY.isoformat(), 'amount': '50.000', 'narration': 'Monthly charge'},
            self.employee)
        self.svc.submit(txn, self.employee); self.svc.post(txn, self.employee)
        self.assertEqual(self.gl_balance(), Decimal("-50.000"))

    def test_reverse_restores_balance(self):
        txn = self.svc.create_draft(self._deposit_payload("1000.000"), self.employee)
        self.svc.submit(txn, self.employee); self.svc.post(txn, self.employee)
        self.assertEqual(self.gl_balance(), Decimal("1000.000"))
        self.svc.reverse(txn, TODAY, "error", self.employee)
        txn.refresh_from_db()
        self.assertEqual(txn.status, BankTransactionStatus.REVERSED)
        self.assertEqual(self.gl_balance(), Decimal("0.000"))

    def test_transfer_moves_between_accounts(self):
        # fund source first
        dep = self.svc.create_draft(self._deposit_payload("3000.000"), self.employee)
        self.svc.submit(dep, self.employee); self.svc.post(dep, self.employee)
        pair = self.svc.create_transfer({
            'from_bank_account': str(self.bank_account.pk),
            'to_bank_account': str(self.bank_account2.pk),
            'txn_date': TODAY.isoformat(), 'amount': '1000.000'}, self.employee)
        self.assertEqual(pair.out_txn.status, BankTransactionStatus.POSTED)
        self.assertEqual(pair.in_txn.status, BankTransactionStatus.POSTED)
        self.assertEqual(self.gl_balance(self.bank_account), Decimal("2000.000"))
        self.assertEqual(self.gl_balance(self.bank_account2), Decimal("1000.000"))

    def test_cannot_post_unsubmitted(self):
        txn = self.svc.create_draft(self._deposit_payload(), self.employee)
        with self.assertRaises(ValidationError):
            self.svc._poster.post(txn)

    def test_transfer_requires_distinct_accounts(self):
        with self.assertRaises(ValidationError):
            self.svc.create_transfer({
                'from_bank_account': str(self.bank_account.pk),
                'to_bank_account': str(self.bank_account.pk),
                'txn_date': TODAY.isoformat(), 'amount': '100.000'}, self.employee)
