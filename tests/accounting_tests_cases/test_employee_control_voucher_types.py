"""
Loan and advance disbursements use the same per-method voucher types salary does.

``PayrollAccountingConfig`` carries a bank, a cash and a cheque payment journal. Salary
disbursement has always picked one by method; loan and advance disbursements used to land
on ``disbursement_journal`` whatever the method. These pin the routing for both the
single-disbursement and the batch paths, the fallback when a method's journal is unset, and
the batch split: a batch that mixes methods posts one voucher per method, in one call.
"""

from decimal import Decimal
from unittest import mock

from accounting.models import Account, JournalEntry, Journal
from accounting.payroll_accounting.models import HRMVoucherDocumentLink
from accounting.payroll_accounting.utils.config_resolver import (
    resolve_payment_journal,
    resolve_salary_payment_journal,
)
from accounting.payroll_accounting.utils.employee_advance_posting_service import (
    post_employee_advance_disbursement,
    post_employee_advance_disbursement_batch,
)
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_disbursement,
    post_employee_loan_disbursement_batch,
)
from accounting.payroll_accounting.utils.payroll_disbursement_posting_service import (
    post_payroll_disbursement,
)

from .test_payroll_disbursement_posting import TODAY, PayrollDisbursementBase

ISSUE_CHEQUE = 'accounting.payroll_accounting.utils.payment_mechanism.issue_cheque'


class EmployeeControlVoucherTypeBase(PayrollDisbursementBase):

    def setUp(self):
        def journal(name, category):
            return Journal.objects.create(
                company=self.company, name=name, category=category,
                default_currency=self.currency,
            )

        def account(code, name):
            return Account.objects.create(
                company=self.company, code=code, name=name,
                account_type='ASSET', normal_balance='DEBIT',
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        self.bank_journal = journal('Bank Payment Voucher', 'BANK')
        self.cash_journal = journal('Cash Payment Voucher', 'CASH')
        self.cheque_journal = journal('Cheque Payment Voucher', 'BANK')
        self.cash_ledger = account('1010', 'Cash on Hand')
        self.loan_receivable = account('1310', 'Employee Loan Receivable')
        self.advance_control = account('1320', 'Employee Advance')

        self.config.bank_payment_journal = self.bank_journal
        self.config.cash_payment_journal = self.cash_journal
        self.config.cheque_payment_journal = self.cheque_journal
        self.config.default_cash_account = self.cash_ledger
        self.config.default_payroll_bank_account = self.bank_account
        self.config.employee_loan_receivable = self.loan_receivable
        self.config.employee_advance = self.advance_control
        self.config.save()


class ResolverTests(EmployeeControlVoucherTypeBase):

    def test_each_method_resolves_to_its_own_journal(self):
        self.assertEqual(resolve_payment_journal(self.config, 'BANK'), self.bank_journal)
        self.assertEqual(resolve_payment_journal(self.config, 'CASH'), self.cash_journal)
        self.assertEqual(resolve_payment_journal(self.config, 'CHEQUE'), self.cheque_journal)

    def test_the_old_name_is_the_same_function(self):
        self.assertIs(resolve_salary_payment_journal, resolve_payment_journal)

    def test_an_unknown_method_is_refused(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            resolve_payment_journal(self.config, 'MOBILE')


class SingleDisbursementVoucherTypeTests(EmployeeControlVoucherTypeBase):

    def _loan(self, method, pk, **extra):
        return post_employee_loan_disbursement(
            company=self.company,
            payload={
                'loan_disbursement_id': pk, 'employee_id': 'D1', 'amount': '5000',
                'disbursement_date': TODAY.isoformat(), 'payment_method': method,
                **extra,
            },
        )

    def test_loan_paid_by_bank_uses_the_bank_payment_voucher(self):
        entry, amount = self._loan('BANK', 'LD-BANK')
        self.assertEqual(amount, Decimal('5000.00'))
        self.assertEqual(entry.journal_id, self.bank_journal.pk)
        self.assertTrue(entry.doc_no.startswith(self.bank_journal.sequence_prefix))

    def test_loan_paid_in_cash_uses_the_cash_payment_voucher(self):
        entry, _ = self._loan('CASH', 'LD-CASH')
        self.assertEqual(entry.journal_id, self.cash_journal.pk)

    def test_loan_paid_by_cheque_uses_the_cheque_payment_voucher(self):
        # issue_cheque is covered elsewhere; this fixture's cost centres carry no project.
        with mock.patch(ISSUE_CHEQUE, return_value=None):
            entry, _ = self._loan(
                'CHEQUE', 'LD-CHQ', cheque={'cheque_book_id': str(self.cheque_book.pk)},
            )
        self.assertEqual(entry.journal_id, self.cheque_journal.pk)

    def test_advance_paid_in_cash_uses_the_cash_payment_voucher(self):
        entry, _ = post_employee_advance_disbursement(
            company=self.company,
            payload={
                'advance_disbursement_id': 'AD-CASH', 'employee_id': 'D2',
                'amount': '1500', 'disbursement_date': TODAY.isoformat(),
                'payment_method': 'CASH',
            },
        )
        self.assertEqual(entry.journal_id, self.cash_journal.pk)
        self.assertTrue(entry.lines.filter(account=self.advance_control, debit=1500).exists())

    def test_an_unset_method_journal_falls_back_to_the_disbursement_journal(self):
        self.config.bank_payment_journal = None
        self.config.save(update_fields=['bank_payment_journal'])
        entry, _ = self._loan('BANK', 'LD-FALLBACK')
        self.assertEqual(entry.journal_id, self.disbursement_journal.pk)

    def test_a_retry_returns_the_same_voucher(self):
        first, _ = self._loan('CASH', 'LD-RETRY')
        again, amount = self._loan('CASH', 'LD-RETRY')
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(amount, Decimal('5000.00'))


class BatchDisbursementVoucherTypeTests(EmployeeControlVoucherTypeBase):

    def _batch(self, items, service=post_employee_loan_disbursement_batch, **extra):
        return service(
            company=self.company,
            payload={
                'disbursement_date': TODAY.isoformat(), 'payment_method': 'BANK',
                'items': items, **extra,
            },
        )

    @staticmethod
    def _item(pk, employee, amount, method=None, id_field='loan_disbursement_id'):
        item = {id_field: pk, 'employee_id': employee, 'amount': amount}
        if method:
            item['payment_method'] = method
        return item

    def test_a_single_method_batch_is_one_voucher_under_its_type_and_keeps_its_key(self):
        entry, total, results = self._batch([
            self._item('L1', 'D1', '1000'), self._item('L2', 'D2', '2000'),
        ])
        self.assertEqual(total, Decimal('3000.00'))
        self.assertEqual(entry.journal_id, self.bank_journal.pk)
        self.assertEqual(entry._payroll_vouchers, [entry])
        # The unsplit key, exactly as before this change.
        self.assertFalse(entry.external_id.endswith('-bank'))
        self.assertEqual({r['voucher_no'] for r in results}, {entry.doc_no})
        self.assertEqual({r['journal_entry_id'] for r in results}, {str(entry.pk)})

    def test_a_mixed_batch_posts_one_voucher_per_method(self):
        entry, total, results = self._batch([
            self._item('M1', 'D1', '1000', 'BANK'),
            self._item('M2', 'D2', '400', 'CASH'),
            self._item('M3', 'D1', '600', 'CASH'),
        ])
        self.assertEqual(total, Decimal('2000.00'))
        vouchers = entry._payroll_vouchers
        self.assertEqual(len(vouchers), 2)
        by_journal = {v.journal_id: v for v in vouchers}
        self.assertEqual(set(by_journal), {self.bank_journal.pk, self.cash_journal.pk})
        self.assertTrue(by_journal[self.bank_journal.pk].external_id.endswith('-bank'))
        self.assertTrue(by_journal[self.cash_journal.pk].external_id.endswith('-cash'))

        # Every member names the voucher that actually covers it.
        by_id = {r['id']: r for r in results}
        self.assertEqual(by_id['M1']['journal_entry_id'],
                         str(by_journal[self.bank_journal.pk].pk))
        self.assertEqual(by_id['M2']['journal_entry_id'],
                         str(by_journal[self.cash_journal.pk].pk))
        self.assertEqual(by_id['M3']['voucher_no'], by_journal[self.cash_journal.pk].doc_no)

        cash_voucher = by_journal[self.cash_journal.pk]
        self.assertEqual(
            sum(l.debit for l in cash_voucher.lines.filter(account=self.loan_receivable)),
            Decimal('1000.00'),
        )

    def test_a_mixed_batch_retried_returns_the_same_vouchers(self):
        items = [self._item('R1', 'D1', '1000', 'BANK'), self._item('R2', 'D2', '400', 'CASH')]
        first, _, _ = self._batch(items)
        count = JournalEntry.objects.count()
        again, total, results = self._batch(items)
        self.assertEqual(JournalEntry.objects.count(), count, 'a retry must not post again')
        self.assertEqual(
            {v.pk for v in again._payroll_vouchers}, {v.pk for v in first._payroll_vouchers},
        )
        self.assertEqual(total, Decimal('1400.00'))
        self.assertTrue(all(r['outcome'] == 'POSTED' for r in results))

    def test_a_voucher_posted_unsplit_before_this_change_is_returned_not_reposted(self):
        # Simulate a mixed batch that went out as one voucher under the old key.
        from accounting.payroll_accounting.utils.posting_support import (
            build_batch_id, build_external_id,
        )
        legacy, _, _ = self._batch([self._item('O1', 'D1', '700', 'BANK')],
                                   batch_id='LEGACY-1')
        self.assertEqual(legacy.external_id, build_external_id('EMP_LOAN_DISB', 'LEGACY-1'))
        again, _, results = self._batch(
            [self._item('O1', 'D1', '700', 'BANK'), self._item('O2', 'D2', '50', 'CASH')],
            batch_id='LEGACY-1',
        )
        self.assertEqual(again.pk, legacy.pk)
        self.assertEqual(again._payroll_vouchers, [legacy])
        self.assertTrue(build_batch_id)  # imported helper stays public

    def test_advance_batch_routes_cash_to_the_cash_voucher(self):
        entry, _, _ = self._batch(
            [self._item('A1', 'D1', '300', 'CASH', id_field='advance_disbursement_id')],
            service=post_employee_advance_disbursement_batch,
        )
        self.assertEqual(entry.journal_id, self.cash_journal.pk)

    def test_the_cheque_group_uses_the_cheque_voucher(self):
        with mock.patch(ISSUE_CHEQUE, return_value=None):
            entry, _, _ = self._batch(
                [self._item('C1', 'D1', '900', 'CHEQUE'), self._item('C2', 'D2', '100', 'CASH')],
                cheque={'cheque_book_id': str(self.cheque_book.pk)},
            )
        journals = {v.journal_id for v in entry._payroll_vouchers}
        self.assertEqual(journals, {self.cheque_journal.pk, self.cash_journal.pk})

    def test_a_failure_in_the_second_method_leaves_no_voucher_behind(self):
        from django.core.exceptions import ValidationError
        from django.db import transaction

        self.config.default_cash_account = None
        self.config.save(update_fields=['default_cash_account'])
        before = JournalEntry.objects.count()
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                self._batch([
                    self._item('F1', 'D1', '1000', 'BANK'),
                    self._item('F2', 'D2', '400', 'CASH'),
                ])
        self.assertEqual(JournalEntry.objects.count(), before)


class SalaryPartialPaymentLinkTests(EmployeeControlVoucherTypeBase):
    """HRM pays one payslip across several vouchers when it pays in parts."""

    def test_two_vouchers_for_one_payslip_keep_two_document_links(self):
        for seq, amount in (('part-1', '400'), ('part-2', '600')):
            post_payroll_disbursement(
                company=self.company,
                payload={
                    'payroll_run_id': 'RUN-PART', 'batch_seq': seq,
                    'payment_date': TODAY.isoformat(),
                    'erp_bank_account_id': str(self.bank_account.pk),
                    'employees': [{
                        'employee_id': 'D1', 'payroll_record_id': 'REC-1',
                        'net_salary': amount, 'payment_method': 'BANK',
                    }],
                },
            )
        links = HRMVoucherDocumentLink.objects.filter(hrm_object_id='REC-1')
        self.assertEqual(links.count(), 2)
        self.assertEqual(sum(l.amount for l in links), Decimal('1000.00'))
