import io
from decimal import Decimal

from accounting.bank_management.models import BankTransactionType
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from accounting.bank_reconciliation.models import (
    BankStatement, LineMatchStatus, ReconciliationStatus,
)
from accounting.bank_reconciliation.utils.reconciliation_service import ReconciliationService
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestReconciliation(BankTreasuryBase):

    def setUp(self):
        self.recon = ReconciliationService()
        self.txn_svc = BankTransactionService()

    def _post_deposit(self, amount="1000.000"):
        txn = self.txn_svc.create_draft({
            'bank_account': str(self.bank_account.pk), 'txn_type': BankTransactionType.DEPOSIT,
            'txn_date': TODAY.isoformat(), 'amount': amount,
            'counterparty_account': str(self.interest_income.pk), 'narration': 'Deposit'},
            self.employee)
        self.txn_svc.submit(txn, self.employee)
        self.txn_svc.post(txn, self.employee)
        return txn

    def _csv(self, rows):
        header = "date,description,ref,amount\n"
        body = "\n".join(f"{d},{desc},{ref},{amt}" for d, desc, ref, amt in rows)
        return io.BytesIO((header + body).encode("utf-8"))

    def _import(self, rows, closing="0"):
        return self.recon.import_statement({
            'bank_account': str(self.bank_account.pk), 'source_format': 'CSV',
            'statement_date': TODAY.isoformat(), 'closing_balance': closing,
        }, self._csv(rows), self.employee)

    def test_import_creates_lines(self):
        stmt = self._import([(TODAY.isoformat(), "Deposit", "R1", "1000.000")])
        self.assertEqual(stmt.lines.count(), 1)

    def test_auto_match_exact(self):
        self._post_deposit("1000.000")
        stmt = self._import([(TODAY.isoformat(), "Deposit", "R1", "1000.000")], closing="1000.000")
        result = self.recon.auto_match(stmt)
        self.assertEqual(result['matched'], 1)
        line = stmt.lines.first()
        line.refresh_from_db()
        self.assertEqual(line.match_status, LineMatchStatus.MATCHED)

    def test_create_adjustment_posts_charge_and_close(self):
        self._post_deposit("1000.000")
        stmt = self._import([
            (TODAY.isoformat(), "Deposit", "R1", "1000.000"),
            (TODAY.isoformat(), "Service charge", "R2", "-50.000"),
        ], closing="950.000")
        self.recon.auto_match(stmt)             # matches the 1000 deposit
        charge_line = stmt.lines.filter(amount=Decimal("-50.000")).first()
        self.recon.create_adjustment(str(charge_line.pk), {
            'txn_type': BankTransactionType.BANK_CHARGE, 'narration': 'Bank charge'}, self.employee)
        charge_line.refresh_from_db()
        self.assertEqual(charge_line.match_status, LineMatchStatus.MATCHED)
        # GL balance now 1000 - 50
        self.assertEqual(self.gl_balance(), Decimal("950.000"))
        recon = stmt.reconciliations.first()
        self.recon.close(str(recon.pk), self.employee)
        recon.refresh_from_db()
        self.assertEqual(recon.status, ReconciliationStatus.CLOSED)
        self.bank_account.refresh_from_db()
        self.assertIsNotNone(self.bank_account.last_reconciled_at)

    def test_close_blocked_with_unmatched(self):
        self._post_deposit("1000.000")
        stmt = self._import([
            (TODAY.isoformat(), "Deposit", "R1", "1000.000"),
            (TODAY.isoformat(), "Mystery", "R9", "-99.000"),
        ], closing="901.000")
        self.recon.auto_match(stmt)
        recon = stmt.reconciliations.first()
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.recon.close(str(recon.pk), self.employee)
