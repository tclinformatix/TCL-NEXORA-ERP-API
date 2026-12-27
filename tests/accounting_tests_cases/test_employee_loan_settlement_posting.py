"""
Money an employee pays back against a loan outside payroll.

One voucher per payment: bank or cash debited, the employee's loan receivable credited with
the principal, and interest income with any interest. Also pinned: the deposit in the bank
book, the voucher type and its fallbacks, a safe retry, and undoing a bounced payment.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankTransaction, TreasuryAccountingConfig
from accounting.models import Account, Journal, JournalEntry
from accounting.payroll_accounting.models import HRMVoucherDocumentLink
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_disbursement, post_employee_loan_settlement,
)
from accounting.payroll_accounting.utils.posting_reversal_service import reverse_payroll_voucher
from accounting.utility_funcs.source_link_resolver import resolve_source_document

from .test_employee_control_voucher_types import EmployeeControlVoucherTypeBase
from .test_payroll_disbursement_posting import TODAY


class LoanSettlementPostingTests(EmployeeControlVoucherTypeBase):

    def setUp(self):
        super().setUp()
        self.interest_income = Account.objects.create(
            company=self.company, code='4100', name='Loan Interest Income',
            account_type='REVENUE', normal_balance='CREDIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        self.receipt_journal = Journal.objects.create(
            company=self.company, name='Employee Receipt Voucher', category='BANK',
            default_currency=self.currency,
        )
        self.config.loan_interest_income = self.interest_income
        self.config.employee_receipt_journal = self.receipt_journal
        self.config.save()

    def _receive(self, pk='R1', principal='20000', interest='0', method='BANK', **extra):
        return post_employee_loan_settlement(company=self.company, payload={
            'loan_settlement_receipt_id': pk, 'hrm_parent_id': '31', 'employee_id': 'D1',
            'principal_amount': principal, 'interest_amount': interest,
            'receipt_date': TODAY.isoformat(), 'payment_method': method, **extra,
        })

    def test_bank_receipt_debits_bank_and_credits_the_employees_loan(self):
        entry, amount = self._receive()
        self.assertEqual(amount, Decimal('20000.00'))
        self.assertEqual(entry.status, 'SUBMITTED')
        self.assertEqual(entry.journal_id, self.receipt_journal.pk)
        debit = entry.lines.get(debit__gt=0)
        credit = entry.lines.get(credit__gt=0)
        self.assertEqual((debit.account_id, debit.debit),
                         (self.bank_ledger.pk, Decimal('20000.00')))
        self.assertEqual((credit.account_id, credit.credit),
                         (self.loan_receivable.pk, Decimal('20000.00')))
        self.assertIsNotNone(credit.subsidiary_entity_id)

    def test_interest_is_credited_to_income_and_the_voucher_balances(self):
        entry, amount = self._receive(principal='19500', interest='500')
        self.assertEqual(amount, Decimal('20000.00'))
        self.assertEqual(entry.lines.get(account=self.interest_income).credit, Decimal('500.00'))
        self.assertEqual(entry.lines.get(account=self.loan_receivable).credit, Decimal('19500.00'))
        self.assertEqual(sum(l.debit for l in entry.lines.all()),
                         sum(l.credit for l in entry.lines.all()))

    def test_interest_only_receipt_posts_no_receivable_line(self):
        entry, _ = self._receive(principal='0', interest='500')
        self.assertFalse(entry.lines.filter(account=self.loan_receivable).exists())

    def test_the_bank_book_records_a_deposit(self):
        entry, _ = self._receive()
        txn = BankTransaction.objects.get(journal_entry=entry)
        self.assertEqual((txn.txn_type, txn.direction, txn.status),
                         ('DEPOSIT', 'DEBIT', 'SUBMITTED'))

    def test_a_disbursement_is_still_a_withdrawal(self):
        entry, _ = post_employee_loan_disbursement(company=self.company, payload={
            'loan_disbursement_id': 'LD1', 'employee_id': 'D1', 'amount': '5000',
            'disbursement_date': TODAY.isoformat(), 'payment_method': 'BANK',
        })
        txn = BankTransaction.objects.get(journal_entry=entry)
        self.assertEqual((txn.txn_type, txn.direction), ('WITHDRAWAL', 'CREDIT'))

    def test_cash_receipt_has_no_bank_transaction(self):
        entry, _ = self._receive(method='CASH')
        self.assertEqual(entry.lines.get(debit__gt=0).account_id, self.cash_ledger.pk)
        self.assertFalse(BankTransaction.objects.filter(journal_entry=entry).exists())

    def test_an_employees_cheque_is_banked_without_using_a_company_leaf(self):
        entry, _ = self._receive(method='CHEQUE', cheque_number='778812')
        self.assertIsNone(entry._payroll_cheque)
        self.assertEqual(entry.reference, '778812')
        self.assertIn('778812', entry.narration)
        self.assertEqual(BankTransaction.objects.get(journal_entry=entry).direction, 'DEBIT')

    def test_receipt_journal_falls_back_to_treasury_then_disbursement(self):
        self.config.employee_receipt_journal = None
        self.config.save()
        entry, _ = self._receive(pk='F1')
        self.assertEqual(entry.journal_id, self.disbursement_journal.pk)
        TreasuryAccountingConfig.objects.filter(company=self.company).update(
            receipt_journal=self.cash_journal)
        entry, _ = self._receive(pk='F2')
        self.assertEqual(entry.journal_id, self.cash_journal.pk)

    def test_a_retry_returns_the_same_voucher(self):
        first, _ = self._receive()
        count = JournalEntry.objects.count()
        again, amount = self._receive()
        self.assertEqual((again.pk, amount), (first.pk, Decimal('20000.00')))
        self.assertEqual(JournalEntry.objects.count(), count)

    def test_nonsense_amounts_and_missing_interest_account_are_refused(self):
        for principal, interest in (('0', '0'), ('-5', '10'), ('100', '-1')):
            with self.subTest(principal=principal), self.assertRaises(ValidationError):
                self._receive(principal=principal, interest=interest)
        self.config.loan_interest_income = None
        self.config.save()
        with self.assertRaisesMessage(ValidationError, 'loan_interest_income'):
            self._receive(interest='10')

    def test_an_unposted_receipt_can_be_cancelled_and_posted_again(self):
        entry, _ = self._receive()
        _, original, outcome = reverse_payroll_voucher(
            company=self.company, source_type='EMP_LOAN_SETTLE', hrm_object_id='R1',
            reason='Cheque bounced', release_key=True)
        self.assertEqual((original.pk, outcome), (entry.pk, 'CANCELLED'))
        self.assertEqual(BankTransaction.objects.get(journal_entry=entry).status, 'CANCELLED')
        again, _ = self._receive()
        self.assertNotEqual(again.pk, entry.pk)

    def test_the_voucher_links_back_to_its_settlement(self):
        entry, _ = self._receive()
        link = HRMVoucherDocumentLink.objects.get(journal_entry=entry)
        self.assertEqual((link.hrm_object_id, link.amount), ('R1', Decimal('20000.00')))
        self.assertIn(f'loan/loan-repayments/settlements/31?company={self.company.pk}',
                      resolve_source_document(entry)['frontend_route'])
