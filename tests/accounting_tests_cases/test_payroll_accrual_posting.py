"""
Tests for ``post_payroll_accrual`` — the monthly salary accrual voucher.

This path had **no test at all**, which is how both defects fixed here survived:

* **Tax merged.** ``LineAccumulator`` keys on (account, cost centre, subsidiary, side), and
  the tax credit passed no subsidiary — so every employee's withholding collapsed into one
  line per cost centre, described by a sentence that named nobody. Withheld tax is money
  held on behalf of a named individual and remitted against their TIN; the sub-ledger
  statement that should have answered "how much did we withhold from this person" had
  nothing in it.
* **Mess fooding anonymous.** The canteen charge reaches ERP with no ``DeductionType``
  behind it, so it carried no ``component_ref_id`` and posted to the other-deductions
  catch-all, indistinguishable from every other unmapped deduction. HRM now stamps it with
  the ``MESS_FOODING`` sentinel and it routes to ``mess_fooding_payable``.

The two want *opposite* granularity, which is the point of the pairing below: tax is one
line **per employee**, mess fooding is one line **per cost centre**. Both are asserted here
so a future change to the accumulator key cannot quietly flip either.

``loan_interest_income`` is covered too: it merges per cost centre, so its description must
name no one — it used to use ``accrual_employee_line``, and on a merged line the surviving
name was whichever employee happened to be processed first.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from accounting.models import (
    Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal,
)
from accounting.payroll_accounting.models import (
    MESS_FOODING_REF_ID,
    PayrollAccountingConfig,
)
from accounting.payroll_accounting.utils.payroll_accrual_posting_service import (
    post_payroll_accrual,
)
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

TODAY = date.today()


class PayrollAccrualBase(TestCase):
    """One company, two locations with a cost centre each, and a full account set."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='ACC01', company_name='Accrual Test Co', company_short_name='ATC',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        CompanyAccountingConfig.objects.create(
            company=cls.company, coa_type='SINGLE', currency=cls.currency,
        )

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')

        cls.location_a = LocationModelSnapshot.objects.create(
            reference_id='10', reference_source='hrm', location_name='Head Office',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_a = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_a, cost_center_name='Head Office CC',
        )
        cls.location_b = LocationModelSnapshot.objects.create(
            reference_id='11', reference_source='hrm', location_name='Site B',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_b = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_b, cost_center_name='Site B CC',
        )

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb,
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.basic_expense = acc('5100', 'Basic Salary Expense', 'EXPENSE', 'DEBIT')
        cls.allowance_expense = acc('5110', 'Allowance Expense', 'EXPENSE', 'DEBIT')
        cls.salary_payable = acc('2100', 'Salary Payable', 'LIABILITY', 'CREDIT')
        cls.tax_payable = acc('2110', 'Tax Payable', 'LIABILITY', 'CREDIT')
        cls.other_payable = acc('2120', 'Other Deductions Payable', 'LIABILITY', 'CREDIT')
        cls.mess_payable = acc('2130', 'Mess Fooding Payable', 'LIABILITY', 'CREDIT')
        cls.loan_receivable = acc('1300', 'Employee Loan Receivable', 'ASSET', 'DEBIT')
        cls.advance_account = acc('1310', 'Employee Advance', 'ASSET', 'DEBIT')
        cls.interest_income = acc('4200', 'Loan Interest Income', 'REVENUE', 'CREDIT')

        cls.payroll_journal = Journal.objects.create(
            company=cls.company, name='Payroll Journal', category='GENERAL',
            default_currency=cls.currency,
        )

        cls.config = PayrollAccountingConfig.objects.create(
            company=cls.company,
            payroll_journal=cls.payroll_journal,
            basic_salary_expense=cls.basic_expense,
            allowance_expense_default=cls.allowance_expense,
            salary_payable=cls.salary_payable,
            tax_payable=cls.tax_payable,
            other_deductions_payable_default=cls.other_payable,
            mess_fooding_payable=cls.mess_payable,
            employee_loan_receivable=cls.loan_receivable,
            employee_advance=cls.advance_account,
            loan_interest_income=cls.interest_income,
        )

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )

        # Two employees in the same cost centre, one in another — enough to tell "one line
        # per employee" apart from "one line per cost centre" in a single voucher.
        cls.emp1 = cls._employee('A1', 'Ayesha Rahman', cls.location_a)
        cls.emp2 = cls._employee('A2', 'Bashir Uddin', cls.location_a)
        cls.emp3 = cls._employee('A3', 'Chowdhury Kabir', cls.location_b)

    @classmethod
    def _employee(cls, employee_id, name, location):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name,
            employee_status='Active', company_reference_id=cls.company.reference_id,
            working_location_id=location.reference_id,
        )

    # ---------------------------------------------------------------- payload

    @staticmethod
    def _row(employee_id, *, base='30000', tax='0', mess='0', other='0',
             loan_principal='0', loan_interest='0', advance='0'):
        """One employee row whose net is derived, so the voucher balances by construction."""
        gross = Decimal(base)
        deductions = []
        if Decimal(mess):
            deductions.append({
                'component_ref_id': MESS_FOODING_REF_ID,
                'label': 'Mess Fooding',
                'amount': mess,
            })
        if Decimal(other):
            deductions.append({
                'component_ref_id': None, 'label': 'Welfare Fund', 'amount': other,
            })
        withheld = (
            Decimal(tax) + Decimal(mess) + Decimal(other)
            + Decimal(loan_principal) + Decimal(loan_interest) + Decimal(advance)
        )
        return {
            'employee_id': employee_id,
            'base_salary': base,
            'net_salary': str(gross - withheld),
            'tax': tax,
            'deductions': deductions,
            'loan_principal': loan_principal,
            'loan_interest': loan_interest,
            'advance_recovery': advance,
        }

    def _post(self, rows, run_id='RUN-1'):
        return post_payroll_accrual(
            company=self.company,
            payload={
                'payroll_run_id': run_id,
                'run_label': 'August 2026 Payroll',
                'accrual_date': date(TODAY.year, 8, 31).isoformat(),
                'period_start': date(TODAY.year, 8, 1).isoformat(),
                'period_end': date(TODAY.year, 8, 31).isoformat(),
                'employees': rows,
            },
        )


class TaxIsPostedPerEmployeeTests(PayrollAccrualBase):
    """Tax withheld belongs to a person, so it must not merge across a cost centre."""

    def test_two_employees_in_one_cost_centre_get_two_tax_lines(self):
        entry, _ = self._post([
            self._row('A1', tax='2000'),
            self._row('A2', tax='3000'),
        ])

        tax_lines = entry.lines.filter(account=self.tax_payable)
        self.assertEqual(tax_lines.count(), 2)
        self.assertEqual(
            sorted(line.credit for line in tax_lines),
            [Decimal('2000'), Decimal('3000')],
        )
        # Same cost centre on both — it is the subsidiary, not the centre, that splits them.
        self.assertEqual({line.cost_center_id for line in tax_lines}, {self.cc_a.pk})

    def test_each_tax_line_carries_the_employee_subsidiary(self):
        entry, _ = self._post([self._row('A1', tax='2000')])

        tax_line = entry.lines.get(account=self.tax_payable)
        self.assertIsNotNone(
            tax_line.subsidiary_entity_id,
            'Tax payable must carry the employee sub-ledger, or the per-person withholding '
            'statement is empty.',
        )
        salary_line = entry.lines.get(account=self.salary_payable)
        self.assertEqual(tax_line.subsidiary_entity_id, salary_line.subsidiary_entity_id)

    def test_the_tax_line_description_names_the_employee(self):
        entry, _ = self._post([self._row('A1', tax='2000')])

        tax_line = entry.lines.get(account=self.tax_payable)
        self.assertIn('A1', tax_line.description)

    def test_zero_tax_produces_no_tax_line(self):
        entry, _ = self._post([self._row('A1', tax='0')])

        self.assertFalse(entry.lines.filter(account=self.tax_payable).exists())


class MessFoodingIsPostedPerCostCentreTests(PayrollAccrualBase):
    """Meal money is the canteen's, not an employee balance — it stays merged per centre."""

    def test_mess_fooding_routes_to_its_own_account(self):
        entry, _ = self._post([self._row('A1', mess='1200')])

        mess_line = entry.lines.get(account=self.mess_payable)
        self.assertEqual(mess_line.credit, Decimal('1200'))
        # Nothing should have leaked into the catch-all.
        self.assertFalse(entry.lines.filter(account=self.other_payable).exists())

    def test_employees_in_one_cost_centre_share_a_single_mess_fooding_line(self):
        entry, _ = self._post([
            self._row('A1', mess='1200'),
            self._row('A2', mess='800'),
        ])

        mess_lines = entry.lines.filter(account=self.mess_payable)
        self.assertEqual(mess_lines.count(), 1)
        self.assertEqual(mess_lines.first().credit, Decimal('2000'))
        self.assertIsNone(mess_lines.first().subsidiary_entity_id)

    def test_separate_cost_centres_get_separate_mess_fooding_lines(self):
        """The whole point of keeping it cost-centre-wise: the canteen bills per site."""
        entry, _ = self._post([
            self._row('A1', mess='1200'),
            self._row('A3', mess='500'),
        ])

        mess_lines = entry.lines.filter(account=self.mess_payable)
        self.assertEqual(mess_lines.count(), 2)
        self.assertEqual(
            {line.cost_center_id: line.credit for line in mess_lines},
            {self.cc_a.pk: Decimal('1200'), self.cc_b.pk: Decimal('500')},
        )

    def test_an_unconfigured_company_still_posts_to_the_catch_all(self):
        """Optional by design: adding the account must not stop an existing company posting."""
        self.config.mess_fooding_payable = None
        self.config.save(update_fields=['mess_fooding_payable'])

        entry, _ = self._post([self._row('A1', mess='1200')])

        self.assertFalse(entry.lines.filter(account=self.mess_payable).exists())
        self.assertEqual(
            entry.lines.get(account=self.other_payable).credit, Decimal('1200'),
        )

    def test_other_deductions_still_reach_the_catch_all(self):
        entry, _ = self._post([self._row('A1', mess='1200', other='300')])

        self.assertEqual(entry.lines.get(account=self.mess_payable).credit, Decimal('1200'))
        self.assertEqual(entry.lines.get(account=self.other_payable).credit, Decimal('300'))


class MessFoodingFollowsTheMessNotTheEaterTests(PayrollAccrualBase):
    """The credit clears the advance of the site that fed people, not of their own site.

    The company fronts a mess's money against the site running it, so the recovery has to
    come back to that same site or the advance never nets to zero there. People do eat at a
    mess that is not their own site — on the run this was built against, 73,922 of 726,288
    did — so the two cost centres genuinely differ.
    """

    @staticmethod
    def _mess_at(row, location_reference_id):
        """Tag the row's mess fooding component with the mess's location, as HRM does."""
        for deduction in row['deductions']:
            if deduction['label'] == 'Mess Fooding':
                deduction['cost_center_location_ref'] = location_reference_id
        return row

    def test_the_credit_goes_to_the_mess_cost_centre_not_the_employee_one(self):
        # A1 works at Head Office but ate at Site B's mess.
        entry, _ = self._post([
            self._mess_at(self._row('A1', mess='1200'), self.location_b.reference_id),
        ])

        mess_line = entry.lines.get(account=self.mess_payable)
        self.assertEqual(mess_line.credit, Decimal('1200'))
        self.assertEqual(mess_line.cost_center_id, self.cc_b.pk)
        # Their salary still belongs to the project that employs them.
        self.assertEqual(
            entry.lines.get(account=self.basic_expense).cost_center_id, self.cc_a.pk,
        )

    def test_eaters_from_different_sites_merge_onto_the_one_mess(self):
        entry, _ = self._post([
            self._mess_at(self._row('A1', mess='1200'), self.location_b.reference_id),
            self._mess_at(self._row('A3', mess='500'), self.location_b.reference_id),
        ])

        mess_lines = entry.lines.filter(account=self.mess_payable)
        self.assertEqual(mess_lines.count(), 1)
        self.assertEqual(mess_lines.first().credit, Decimal('1700'))
        self.assertEqual(mess_lines.first().cost_center_id, self.cc_b.pk)

    def test_one_employee_fed_by_two_messes_splits_across_both(self):
        """HRM apportions the deduction per mess; each part lands on its own site."""
        row = self._row('A1', mess='1200')
        row['deductions'] = [
            {'component_ref_id': MESS_FOODING_REF_ID, 'label': 'Mess Fooding',
             'amount': '700', 'cost_center_location_ref': self.location_a.reference_id},
            {'component_ref_id': MESS_FOODING_REF_ID, 'label': 'Mess Fooding',
             'amount': '500', 'cost_center_location_ref': self.location_b.reference_id},
        ]
        entry, _ = self._post([row])

        mess_lines = entry.lines.filter(account=self.mess_payable)
        self.assertEqual(
            {line.cost_center_id: line.credit for line in mess_lines},
            {self.cc_a.pk: Decimal('700'), self.cc_b.pk: Decimal('500')},
        )

    def test_an_unknown_mess_location_falls_back_to_the_employees_cost_centre(self):
        """A credit on a vaguer cost centre beats refusing to post the month's payroll."""
        entry, _ = self._post([
            self._mess_at(self._row('A1', mess='1200'), '99999-not-a-location'),
        ])

        mess_line = entry.lines.get(account=self.mess_payable)
        self.assertEqual(mess_line.credit, Decimal('1200'))
        self.assertEqual(mess_line.cost_center_id, self.cc_a.pk)

    def test_a_component_with_no_mess_location_is_unchanged(self):
        """Older HRM payloads carry no location, and must keep posting as they did."""
        entry, _ = self._post([self._row('A1', mess='1200')])

        self.assertEqual(
            entry.lines.get(account=self.mess_payable).cost_center_id, self.cc_a.pk,
        )


class MergedLinesNameNobodyTests(PayrollAccrualBase):

    def test_loan_interest_merges_and_its_description_names_no_employee(self):
        entry, _ = self._post([
            self._row('A1', loan_principal='1000', loan_interest='100'),
            self._row('A2', loan_principal='2000', loan_interest='200'),
        ])

        interest_lines = entry.lines.filter(account=self.interest_income)
        self.assertEqual(interest_lines.count(), 1)
        self.assertEqual(interest_lines.first().credit, Decimal('300'))
        description = interest_lines.first().description
        self.assertNotIn('A1', description)
        self.assertNotIn('A2', description)

        # The principal beside it is a per-employee balance and does split.
        self.assertEqual(entry.lines.filter(account=self.loan_receivable).count(), 2)


class AccrualStillBalancesTests(PayrollAccrualBase):

    def test_a_run_with_every_component_balances(self):
        entry, total = self._post([
            self._row('A1', base='30000', tax='2000', mess='1200', other='300',
                      loan_principal='1000', loan_interest='100', advance='500'),
            self._row('A2', base='40000', tax='3000', mess='800',
                      advance='2000'),
            self._row('A3', base='25000', tax='1000', mess='500'),
        ])

        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(debit, credit)
        self.assertEqual(debit, Decimal('95000.00'))
        self.assertEqual(total, Decimal('95000.00'))

    def test_posting_the_same_run_twice_returns_the_first_voucher(self):
        entry, total = self._post([self._row('A1', tax='2000')], run_id='RUN-DUP')
        again, again_total = self._post([self._row('A1', tax='2000')], run_id='RUN-DUP')

        self.assertEqual(entry.pk, again.pk)
        self.assertEqual(total, again_total)


class CostCentreFollowsTheHrmRecordTests(PayrollAccrualBase):
    """HRM sends the location each record was calculated against; ERP charges that one."""

    def test_a_transferred_employee_is_charged_to_the_site_the_record_names(self):
        # A1's snapshot says Head Office; HRM calculated the record against Site B.
        row = self._row('A1')
        row['payroll_location_id'] = self.location_b.reference_id
        entry, _ = self._post([row])

        self.assertEqual(
            entry.lines.get(account=self.basic_expense).cost_center_id, self.cc_b.pk,
        )

    def test_a_row_without_a_location_keeps_the_snapshot_cost_centre(self):
        """Older HRM payloads carry no location, and must keep posting as they did."""
        entry, _ = self._post([self._row('A1')])

        self.assertEqual(
            entry.lines.get(account=self.basic_expense).cost_center_id, self.cc_a.pk,
        )


class CarriedComponentsTests(PayrollAccrualBase):
    """An arrear collected from an earlier payroll credits the same account as this month's
    amount of its family, on a line of its own so the ledger shows what was recovered late."""

    def test_a_carried_advance_credits_the_advance_receivable_on_its_own_line(self):
        row = self._row('A1', advance='1500')
        row['advance_recovery_carried'] = '500'
        entry, _ = self._post([row])

        lines = entry.lines.filter(account=self.advance_account).order_by('credit')
        self.assertEqual([line.credit for line in lines], [Decimal('500'), Decimal('1000')])
        carried = lines.get(credit=Decimal('500'))
        self.assertIn('carried from earlier period', carried.description)
        self.assertEqual({line.subsidiary_entity_id for line in lines},
                         {entry.lines.get(account=self.salary_payable).subsidiary_entity_id})

    def test_carried_tax_and_loan_credit_their_own_accounts(self):
        row = self._row('A1', tax='900', loan_principal='2000')
        row['tax_carried'] = '900'
        row['loan_principal_carried'] = '800'
        entry, _ = self._post([row])

        tax = entry.lines.get(account=self.tax_payable)
        self.assertEqual(tax.credit, Decimal('900'))
        self.assertIn('carried from earlier period', tax.description)
        loans = sorted(line.credit for line in entry.lines.filter(account=self.loan_receivable))
        self.assertEqual(loans, [Decimal('800'), Decimal('1200')])

    def test_a_carried_mess_component_stays_on_the_mess_account_but_on_its_own_line(self):
        row = self._row('A1', mess='1200')
        row['deductions'].append({'component_ref_id': MESS_FOODING_REF_ID,
                                  'label': 'Mess Fooding', 'amount': '300', 'carried': True})
        row['net_salary'] = str(Decimal(row['net_salary']) - Decimal('300'))
        entry, _ = self._post([row])

        lines = entry.lines.filter(account=self.mess_payable).order_by('credit')
        self.assertEqual([line.credit for line in lines], [Decimal('300'), Decimal('1200')])
        self.assertIn('carried from earlier period', lines[0].description)

    def test_a_carried_amount_larger_than_its_total_is_refused(self):
        from django.core.exceptions import ValidationError

        row = self._row('A1', advance='500')
        row['advance_recovery_carried'] = '600'
        with self.assertRaises(ValidationError):
            self._post([row])

    def test_a_payload_without_carried_fields_posts_exactly_as_before(self):
        entry, _ = self._post([self._row('A1', tax='400', advance='700')])
        self.assertEqual(entry.lines.filter(account=self.advance_account).count(), 1)
        self.assertEqual(entry.lines.filter(account=self.tax_payable).count(), 1)
