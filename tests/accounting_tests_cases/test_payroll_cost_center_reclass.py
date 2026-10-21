"""
``post_payroll_cost_center_reclass`` — moving one employee's posted payroll between cost
centres after an admin corrects the record's salary location in HRM.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.payroll_accounting.utils.payroll_cost_center_reclass_service import (
    NO_CHANGE, NOTHING_TO_RECLASS, NothingToPost, post_payroll_cost_center_reclass,
)

from .test_payroll_accrual_posting import TODAY, PayrollAccrualBase


class CostCenterReclassTests(PayrollAccrualBase):

    def _accrue(self, rows=None, run_id='RUN-9'):
        rows = rows or [self._row('A1', tax='1000', advance='500'), self._row('A2')]
        for row in rows:
            row['payroll_location_id'] = self.location_a.reference_id
        self._post(rows, run_id=run_id)
        return rows

    def _reclass(self, row, change_id='1', new_location=None, run_id='RUN-9'):
        return post_payroll_cost_center_reclass(company=self.company, payload={
            'payroll_run_id': run_id, 'payroll_record_id': '77', 'change_id': change_id,
            'old_location_id': self.location_a.reference_id,
            'new_location_id': (new_location or self.location_b).reference_id,
            'reclass_date': date(TODAY.year, 9, 15).isoformat(),
            'reason': 'July salary location fixed', 'run_label': 'July Payroll',
            'accrual_row': dict(row), 'disbursement_batches': [],
        })

    def test_every_leg_of_the_employee_moves_and_the_voucher_balances(self):
        rows = self._accrue()
        entry, total = self._reclass(rows[0])

        lines = list(entry.lines.all())
        self.assertEqual(sum(l.debit for l in lines), sum(l.credit for l in lines))
        self.assertEqual(total, sum(l.debit for l in lines))

        def amount(account, cost_center, side):
            return sum(getattr(l, side) for l in lines
                       if l.account_id == account.pk and l.cost_center_id == cost_center.pk)

        # Expense: off Head Office, onto Site B.
        self.assertEqual(amount(self.basic_expense, self.cc_a, 'credit'), Decimal('30000'))
        self.assertEqual(amount(self.basic_expense, self.cc_b, 'debit'), Decimal('30000'))
        # Employee-tagged legs follow: net pay, tax and the advance recovery.
        self.assertEqual(amount(self.salary_payable, self.cc_a, 'debit'), Decimal('28500'))
        self.assertEqual(amount(self.salary_payable, self.cc_b, 'credit'), Decimal('28500'))
        self.assertEqual(amount(self.tax_payable, self.cc_b, 'credit'), Decimal('1000'))
        self.assertEqual(amount(self.advance_account, self.cc_a, 'debit'), Decimal('500'))
        # The other employee on the same cost centre is untouched.
        self.assertTrue(all(l.subsidiary_entity is None or 'A2' not in (l.description or '')
                            for l in lines))
        self.assertEqual(entry.status, 'SUBMITTED')

    def test_a_retry_returns_the_same_voucher(self):
        rows = self._accrue()
        first, _ = self._reclass(rows[0])
        second, _ = self._reclass(rows[0])
        self.assertEqual(first.pk, second.pk)

    def test_moving_to_the_cost_centre_it_is_already_on_posts_nothing(self):
        rows = self._accrue()
        with self.assertRaises(NothingToPost) as caught:
            self._reclass(rows[0], new_location=self.location_a)
        self.assertEqual(caught.exception.outcome, NO_CHANGE)

    def test_a_run_with_no_accrual_has_nothing_to_reclass(self):
        with self.assertRaises(NothingToPost) as caught:
            self._reclass(self._row('A1'), run_id='NEVER-POSTED')
        self.assertEqual(caught.exception.outcome, NOTHING_TO_RECLASS)

    def test_figures_that_differ_from_the_posted_accrual_are_refused(self):
        rows = self._accrue()
        changed = dict(rows[0])
        changed['tax'] = '1500'
        changed['net_salary'] = str(Decimal(changed['net_salary']) - Decimal('500'))
        with self.assertRaises(ValidationError) as caught:
            self._reclass(changed)
        self.assertIn('ACCRUAL_MISMATCH', str(caught.exception))

    def test_a_second_correction_starts_from_where_the_first_left_it(self):
        rows = self._accrue()
        self._reclass(rows[0], change_id='1')
        back, _ = self._reclass(rows[0], change_id='2', new_location=self.location_a)
        salary = [l for l in back.lines.all() if l.account_id == self.salary_payable.pk]
        # B -> A: debit Site B, credit Head Office.
        self.assertEqual({(l.cost_center_id, l.debit > 0) for l in salary},
                         {(self.cc_b.pk, True), (self.cc_a.pk, False)})
