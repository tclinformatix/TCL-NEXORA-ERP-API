"""
One voucher for a batch, not one per employee.

The legacy opening-balance backfill posted a voucher per loan and a voucher per advance. A
company with four hundred staff each holding one of each got eight hundred SUBMITTED vouchers
in one command run, all of them queued for the same approval, for what is a single accounting
event: here is the debt we are carrying in from the old system. Nobody reviews eight hundred
vouchers, and the ledger is no more accurate for having them.

These tests pin the three properties that make consolidating safe:

1. **The sub-ledger loses nothing.** Each employee keeps a debit line of their own, tagged to
   their own subsidiary entity, so ``Σ subsidiary balances == the control account balance``
   exactly as before. Only the contra side merges.

2. **A member cannot be posted twice.** The per-object voucher was protected by
   ``JournalEntry.external_id`` — the key *was* the loan id. A batch voucher keys on a digest
   of its members, which protects a retry of that batch and says nothing about a member
   arriving in a different one. ``HRMVoucherDocumentLink`` closes that hole, and if it ever
   stops doing so this is what says so.

3. **Nothing is posted behind anyone's back.** The voucher rests at SUBMITTED, outside
   ``BALANCE_STATUSES``, like every other payroll voucher.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import (
    Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal,
)
from accounting.payroll_accounting.models import (
    HRMVoucherDocumentLink, HRMVoucherSourceLink, PayrollAccountingConfig,
)
from accounting.payroll_accounting.utils.employee_advance_posting_service import (
    post_employee_advance_opening_balance_batch,
)
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_opening_balance,
    post_employee_loan_opening_balance_batch,
)
from accounting.payroll_accounting.utils.posting_reversal_service import (
    reverse_payroll_voucher,
)
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

TODAY = date.today()


class BatchVoucherBase(TestCase):
    """One company, one cost centre, and the accounts an opening balance needs to post."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='BATCH01', company_name='Batch Voucher Co', company_short_name='BVC',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        CompanyAccountingConfig.objects.create(
            company=cls.company, coa_type='SINGLE', currency=cls.currency,
        )

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')
        cls.location = LocationModelSnapshot.objects.create(
            reference_id='1', reference_source='hrm', location_name='Head Office',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location, cost_center_name='Head Office CC',
        )

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb, created_by_user_type='SYSTEM',
                updated_by_user_type='SYSTEM',
            )

        cls.loan_receivable = acc('1300', 'Employee Loan Receivable', 'ASSET', 'DEBIT')
        cls.advance_account = acc('1310', 'Employee Advance', 'ASSET', 'DEBIT')
        cls.opening_contra = acc('3900', 'Opening Balance Suspense', 'EQUITY', 'CREDIT')

        cls.payroll_journal = Journal.objects.create(
            company=cls.company, name='Payroll Journal', category='GENERAL',
            default_currency=cls.currency,
        )

        cls.payroll_config = PayrollAccountingConfig.objects.create(
            company=cls.company,
            payroll_journal=cls.payroll_journal,
            disbursement_journal=cls.payroll_journal,
            employee_loan_receivable=cls.loan_receivable,
            employee_advance=cls.advance_account,
            employee_control_opening_balance=cls.opening_contra,
        )

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )

        cls.employees = [
            EmployeeModelSnapshot.objects.create(
                employee_id=f'BV{index:03d}', employee_full_name=f'Employee {index}',
                employee_status='Active', company_reference_id=cls.company.reference_id,
                working_location_id=cls.location.reference_id,
            )
            for index in range(1, 4)
        ]

    def _items(self, *amounts, prefix='LOAN', id_field='loan_id'):
        return [
            {
                id_field: f'{prefix}-{index}',
                'employee_id': self.employees[index].employee_id,
                'amount': str(amount),
            }
            for index, amount in enumerate(amounts)
        ]

    def _payload(self, *amounts, **kwargs):
        return {
            'as_of_date': TODAY.isoformat(),
            'items': self._items(*amounts, **kwargs),
        }


class OpeningBalanceBatchTests(BatchVoucherBase):

    def test_a_batch_of_three_loans_posts_one_voucher_with_a_line_each(self):
        entry, total, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00', '5000.00'),
        )

        self.assertIsNotNone(entry)
        self.assertEqual(total, Decimal('35000.00'))
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r['outcome'] == 'POSTED' for r in results))

        # One employee-tagged debit per loan — the sub-ledger is exactly as detailed as it
        # was when each loan had its own voucher.
        debits = entry.lines.filter(debit__gt=0)
        self.assertEqual(debits.count(), 3)
        self.assertEqual(
            {line.subsidiary_entity_id for line in debits}.__len__(), 3,
            'each debit must carry its own employee subsidiary',
        )
        self.assertEqual(
            sorted(line.debit for line in debits),
            [Decimal('5000.00'), Decimal('10000.00'), Decimal('20000.00')],
        )

        # The contra side merges — one line per cost centre, not one per employee. That is
        # the only thing consolidating actually collapses.
        credits = entry.lines.filter(credit__gt=0)
        self.assertEqual(credits.count(), 1)
        self.assertEqual(credits.first().credit, Decimal('35000.00'))
        self.assertEqual(credits.first().account_id, self.opening_contra.id)

    def test_the_voucher_is_left_submitted_and_marked_system_generated(self):
        entry, _, _ = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00'),
        )

        # SUBMITTED is outside accounting.constants.BALANCE_STATUSES, so a backfill moves no
        # balance until finance posts it. A backfill is a set of ordinary vouchers, not a
        # privileged write.
        self.assertEqual(entry.status, 'SUBMITTED')
        self.assertTrue(entry.is_system_generated)
        self.assertEqual(entry.system_source, 'EMP_LOAN_OPENING')
        self.assertIsNotNone(entry.doc_no)

    def test_every_member_is_tagged_on_the_voucher(self):
        entry, _, _ = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00'),
        )

        links = HRMVoucherDocumentLink.objects.filter(journal_entry=entry)
        self.assertEqual(links.count(), 2)
        self.assertEqual(
            set(links.values_list('hrm_object_id', flat=True)), {'LOAN-0', 'LOAN-1'},
        )
        # And a source link naming the batch, so the Source Document panel is not empty.
        self.assertTrue(HRMVoucherSourceLink.objects.filter(journal_entry=entry).exists())

    def test_resending_the_same_batch_returns_the_same_voucher(self):
        payload = self._payload('10000.00', '20000.00')
        first, _, _ = post_employee_loan_opening_balance_batch(
            company=self.company, payload=payload,
        )
        second, _, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload=payload,
        )

        self.assertEqual(first.pk, second.pk)
        self.assertTrue(all(r['outcome'] == 'POSTED' for r in results))

    def test_a_member_already_on_a_live_voucher_is_dropped_and_the_rest_still_post(self):
        """
        The double-post guard, and the reason batching is safe at all.

        The voucher's own key is a digest of its members, so an overlapping batch would pass
        the key check and bring the same loan forward twice. Membership is checked directly
        instead.
        """
        post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00'),
        )

        entry, total, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00'),
        )

        self.assertEqual(total, Decimal('20000.00'), 'only the new member is posted')
        self.assertEqual(entry.lines.filter(debit__gt=0).count(), 1)

        skipped = [r for r in results if r['outcome'] == 'SKIPPED']
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]['id'], 'LOAN-0')

    def test_a_batch_whose_members_are_all_covered_posts_nothing(self):
        payload = self._payload('10000.00', '20000.00')
        post_employee_loan_opening_balance_batch(company=self.company, payload=payload)

        # A different batch id, same members: a re-run of a finished backfill.
        entry, total, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload={**payload, 'batch_id': 'somethingelse'},
        )

        self.assertIsNone(entry, 'nothing to do is a success, not an error')
        self.assertEqual(total, Decimal('0.00'))
        self.assertTrue(all(r['outcome'] == 'SKIPPED' for r in results))

    def test_a_loan_posted_singly_is_visible_to_the_batch_guard(self):
        """
        The two paths have to see each other, or a loan brought forward on its own voucher
        could be brought forward again inside a batch.
        """
        post_employee_loan_opening_balance(
            company=self.company,
            payload={
                'loan_id': 'LOAN-0',
                'employee_id': self.employees[0].employee_id,
                'amount': '10000.00',
                'as_of_date': TODAY.isoformat(),
            },
        )

        _, total, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00'),
        )

        self.assertEqual(total, Decimal('20000.00'))
        self.assertEqual(
            [r['id'] for r in results if r['outcome'] == 'SKIPPED'], ['LOAN-0'],
        )

    def test_loans_and_advances_are_separate_vouchers(self):
        loan_entry, _, _ = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00'),
        )
        advance_entry, _, _ = post_employee_advance_opening_balance_batch(
            company=self.company,
            payload=self._payload('4000.00', prefix='ADV', id_field='advance_id'),
        )

        self.assertNotEqual(loan_entry.pk, advance_entry.pk)
        self.assertEqual(advance_entry.system_source, 'EMP_ADV_OPENING')
        self.assertEqual(
            advance_entry.lines.filter(debit__gt=0).first().account_id,
            self.advance_account.id,
        )

    def test_a_duplicate_member_in_one_batch_is_refused(self):
        payload = self._payload('10000.00')
        payload['items'].append(dict(payload['items'][0]))

        with self.assertRaises(ValidationError) as ctx:
            post_employee_loan_opening_balance_batch(
                company=self.company, payload=payload,
            )
        self.assertIn('twice', str(ctx.exception))

    def test_a_non_positive_amount_is_refused_rather_than_skipped(self):
        with self.assertRaises(ValidationError):
            post_employee_loan_opening_balance_batch(
                company=self.company, payload=self._payload('0.00'),
            )

    def test_an_empty_batch_is_refused(self):
        with self.assertRaises(ValidationError):
            post_employee_loan_opening_balance_batch(
                company=self.company,
                payload={'as_of_date': TODAY.isoformat(), 'items': []},
            )


class BatchReversalTests(BatchVoucherBase):

    def test_a_submitted_batch_voucher_is_archived_and_frees_its_members(self):
        """
        A batch voucher has no ``(source_type, hrm_object_id)`` that names it — its key is a
        digest of its members — so it is reversed by journal entry id. Archiving it must free
        every member, or a corrected backfill could never be posted.
        """
        entry, _, _ = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00'),
        )

        reversal, original, outcome = reverse_payroll_voucher(
            company=self.company, journal_entry_id=str(entry.pk),
            reason='Backfill posted against the wrong contra account',
        )

        self.assertIsNone(reversal, 'an unposted voucher has no mirror worth posting')
        self.assertEqual(outcome, 'CANCELLED')
        self.assertEqual(original.status, 'ARCHIVED')

        # The links survive — they are how the voucher stays readable — but they no longer
        # reserve their members, because the voucher they point at never reached the GL.
        replacement, total, results = post_employee_loan_opening_balance_batch(
            company=self.company, payload=self._payload('10000.00', '20000.00'),
        )
        self.assertIsNotNone(replacement)
        self.assertNotEqual(replacement.pk, entry.pk)
        self.assertEqual(total, Decimal('30000.00'))
        self.assertTrue(all(r['outcome'] == 'POSTED' for r in results))
