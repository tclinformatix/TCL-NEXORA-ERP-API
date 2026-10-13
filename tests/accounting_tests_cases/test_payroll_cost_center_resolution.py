"""
Regression tests for payroll cost centre resolution — the consolidation onto a single
source (``CostCenter.is_payroll_default``) that replaced the old, second
``PayrollLocationCostCenterMap`` table.

Nothing here covered this before: ``build_cost_center_map`` had no dedicated tests, and the
loan/advance disbursement path had a real bug — ``employees=`` was never passed to
``build_cost_center_map`` there, so an employee's explicit ``PayrollEmployeeCostCenter``
assignment was silently ignored and a loan disbursement to them failed with "No cost center
for employee" even though one had been assigned. See ``test_employee_assignment_outranks_
location_on_the_disbursement_path`` below.

The migration that folded every live ``PayrollLocationCostCenterMap`` row onto
``CostCenter.is_payroll_default`` (accounting/payroll_accounting/migrations/0005) was
verified separately, directly against the true_test database: all 19 active overrides
reproduced their exact original resolution after migrating (one of them required
repointing a cost centre with no location of its own — also verified). That model no
longer exists for a TestCase to construct, so it is not re-tested here.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal
from accounting.payroll_accounting.models import PayrollAccountingConfig, PayrollEmployeeCostCenter
from accounting.payroll_accounting.utils.config_resolver import (
    build_cost_center_map,
    find_unassigned_employees,
    get_active_employees,
    payroll_location_ref,
    pin_payroll_locations,
    resolve_cost_center_for_employee,
    validate_cost_center_coverage,
)
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_disbursement,
)
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

TODAY = date.today()


class CostCenterResolutionBase(TestCase):
    """One company, two locations, and the accounts a loan disbursement needs to post."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='CCR01', company_name='Cost Centre Test Co', company_short_name='CCT',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        CompanyAccountingConfig.objects.create(
            company=cls.company, coa_type='SINGLE', currency=cls.currency,
        )

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')

        # A location with exactly one active centre — the simple case.
        cls.location_single = LocationModelSnapshot.objects.create(
            reference_id='1', reference_source='hrm', location_name='Head Office',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_single = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_single, cost_center_name='Head Office CC',
        )

        # A location with two active centres and no default — the ambiguous case.
        cls.location_multi = LocationModelSnapshot.objects.create(
            reference_id='2', reference_source='hrm', location_name='Site B',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_multi_a = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_multi, cost_center_name='Site B - Plant',
        )
        cls.cc_multi_b = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_multi, cost_center_name='Site B - Office',
        )

        # A location with no cost centre at all — the unresolvable case.
        cls.location_none = LocationModelSnapshot.objects.create(
            reference_id='3', reference_source='hrm', location_name='Unmapped Site',
            company_reference_id=cls.company.reference_id, health='active',
        )

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.loan_receivable = acc('1300', 'Employee Loan Receivable', 'ASSET', 'DEBIT')
        cls.cash_account = acc('1010', 'Cash on Hand', 'ASSET', 'DEBIT')

        cls.disbursement_journal = Journal.objects.create(
            company=cls.company, name='Disbursement Journal', category='BANK',
            default_currency=cls.currency,
        )

        cls.payroll_config = PayrollAccountingConfig.objects.create(
            company=cls.company,
            disbursement_journal=cls.disbursement_journal,
            employee_loan_receivable=cls.loan_receivable,
            default_cash_account=cls.cash_account,
        )

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )

    def _employee(self, employee_id, working_location=None, salary_location=None):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=employee_id,
            employee_status='Active', company_reference_id=self.company.reference_id,
            working_location_id=working_location.reference_id if working_location else None,
            salary_location_id=salary_location.reference_id if salary_location else None,
        )


class SingleAndMultiCenterResolutionTests(CostCenterResolutionBase):

    def test_a_location_with_one_active_center_resolves_to_it(self):
        employee = self._employee('E1', working_location=self.location_single)

        cc_map = build_cost_center_map(self.company, self.payroll_config, {'1'})

        self.assertEqual(cc_map.for_employee(employee), self.cc_single)
        self.assertNotIn('1', cc_map.multi_center)

    def test_several_active_centers_with_a_default_resolve_to_the_default(self):
        self.cc_multi_b.is_payroll_default = True
        self.cc_multi_b.save(update_fields=['is_payroll_default'])
        employee = self._employee('E2', working_location=self.location_multi)

        cc_map = build_cost_center_map(self.company, self.payroll_config, {'2'})

        self.assertEqual(cc_map.for_employee(employee), self.cc_multi_b)
        # Still reported as a multi-center location — informational, even though resolved.
        self.assertIn('2', cc_map.multi_center)

    def test_several_active_centers_with_no_default_resolve_to_the_first_by_id(self):
        employee = self._employee('E3', working_location=self.location_multi)

        cc_map = build_cost_center_map(self.company, self.payroll_config, {'2'})

        expected = min([self.cc_multi_a, self.cc_multi_b], key=lambda c: c.pk)
        self.assertEqual(cc_map.for_employee(employee), expected)
        self.assertIn('2', cc_map.multi_center)

    def test_an_unresolvable_employee_is_reported_and_blocks_the_run(self):
        employee = self._employee('E4', working_location=self.location_none)

        unassigned = find_unassigned_employees(self.company, self.payroll_config, [employee])
        self.assertEqual(len(unassigned), 1)
        self.assertEqual(unassigned[0]['employee_id'], 'E4')
        self.assertEqual(unassigned[0]['reason'], 'NO_COST_CENTER')
        # The assignment screen renders these two. They are produced here, beside each
        # other, because the screen used to keep its own copy of the wording and it drifted
        # — still reading "No working location set" after the rule became salary-then-working.
        self.assertEqual(unassigned[0]['reason_label'], 'Location has no cost centre')
        self.assertIn('payroll location', unassigned[0]['reason_display'])

        cc_map = build_cost_center_map(
            self.company, self.payroll_config, {'3'}, employees=[employee],
        )
        with self.assertRaises(ValidationError):
            validate_cost_center_coverage(cc_map, [employee])

    def test_resolve_cost_center_for_employee_raises_naming_the_employee(self):
        employee = self._employee('E5', working_location=self.location_none)
        cc_map = build_cost_center_map(
            self.company, self.payroll_config, {'3'}, employees=[employee],
        )
        with self.assertRaises(ValidationError) as ctx:
            resolve_cost_center_for_employee(employee, cc_map, self.payroll_config)
        self.assertIn('E5', str(ctx.exception))


class ActivePopulationTests(TestCase):
    """Who readiness is judged against — which must be exactly who HRM would pay.

    ``health`` and ``employee_status`` normally move together, because ``upsert_employee``
    derives one from the other. They come apart for a snapshot HRM no longer sends: the sync
    never revisits that row, so it keeps the ``health`` it was first written with for ever.
    One such row — a data-migration artefact present in no HRM feed — sat in the readiness
    population as "1 employee has no cost centre", blocking the ledger for someone who could
    never be paid, and made ERP's active head count disagree with HRM's by exactly it.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='POP01', company_name='Population Test Co', company_short_name='PTC',
        )
        cls.payable = EmployeeModelSnapshot.objects.create(
            employee_id='P1', employee_full_name='Payable Person',
            employee_status='Active', health='active',
            company_reference_id=cls.company.reference_id,
        )
        cls.orphan = EmployeeModelSnapshot.objects.create(
            employee_id='P2MIGRATION', employee_full_name='Data Migration System',
            employee_status='Inactive', health='active',
            company_reference_id=cls.company.reference_id,
        )

    def _population(self):
        return set(get_active_employees(self.company).values_list('employee_id', flat=True))

    def test_only_employees_hrm_would_pay_are_judged(self):
        self.assertEqual(self._population(), {'P1'})

    def test_a_stale_health_flag_cannot_block_the_ledger(self):
        self.assertNotIn(
            'P2MIGRATION', self._population(),
            'an employee HRM no longer pays must not sit in the readiness population',
        )


class EmployeeAssignmentPriorityTests(CostCenterResolutionBase):

    def test_the_payroll_location_outranks_an_employee_assignment(self):
        """
        A resolvable payroll location always wins; a stale assignment cannot move the
        salary to another site's cost centre.
        """
        self.cc_multi_a.is_payroll_default = True
        self.cc_multi_a.save(update_fields=['is_payroll_default'])
        employee = self._employee('E6', working_location=self.location_multi)
        PayrollEmployeeCostCenter.objects.create(
            company=self.company, employee=employee, cost_center=self.cc_single,
            assignment_reason='MANUAL_OVERRIDE',
        )

        cc_map = build_cost_center_map(
            self.company, self.payroll_config, {'2'}, employees=[employee],
        )

        self.assertEqual(cc_map.for_employee(employee), self.cc_multi_a)

    def test_an_assignment_made_under_the_working_location_is_ignored(self):
        """Salary location resolves, so the pin to the working location's centre is not used."""
        employee = self._employee(
            'E6B', working_location=self.location_multi, salary_location=self.location_single,
        )
        PayrollEmployeeCostCenter.objects.create(
            company=self.company, employee=employee, cost_center=self.cc_multi_b,
            assignment_reason='MANUAL_OVERRIDE',
        )

        cc_map = build_cost_center_map(
            self.company, self.payroll_config, {'1'}, employees=[employee],
        )

        self.assertEqual(cc_map.for_employee(employee), self.cc_single)

    def test_an_assignment_fills_in_when_the_location_has_no_cost_center(self):
        employee = self._employee('E6C', working_location=self.location_none)
        PayrollEmployeeCostCenter.objects.create(
            company=self.company, employee=employee, cost_center=self.cc_single,
            assignment_reason='NO_COST_CENTER',
        )

        cc_map = build_cost_center_map(
            self.company, self.payroll_config, {'3'}, employees=[employee],
        )

        self.assertEqual(cc_map.for_employee(employee), self.cc_single)

    def test_employee_assignment_outranks_location_on_the_disbursement_path(self):
        """
        The B4 regression: ``post_employee_control_disbursement`` used to call
        ``build_cost_center_map`` without ``employees=``, so ``PayrollEmployeeCostCenter``
        was invisible to it and a loan disbursement to an assigned employee still failed
        with "No cost center for employee" even though one had been assigned.

        This posts a real loan disbursement voucher and asserts the control-account line
        carries the *assigned* centre, not the one the employee's location would produce.
        """
        employee = self._employee('E7', working_location=self.location_none)
        PayrollEmployeeCostCenter.objects.create(
            company=self.company, employee=employee, cost_center=self.cc_single,
            assignment_reason='NO_COST_CENTER',
        )

        entry, amount = post_employee_loan_disbursement(
            company=self.company,
            payload={
                'loan_disbursement_id': 'LOAN-E7-1',
                'employee_id': 'E7',
                'amount': Decimal('5000.00'),
                'disbursement_date': TODAY.isoformat(),
                'payment_method': 'CASH',
            },
        )

        self.assertEqual(amount, Decimal('5000.00'))
        control_line = entry.lines.get(account=self.loan_receivable)
        self.assertEqual(control_line.cost_center_id, self.cc_single.pk)


class SalaryLocationTests(CostCenterResolutionBase):
    """``payroll_location_ref`` — salary location first, else working location."""

    def test_salary_location_wins_over_working_location(self):
        employee = self._employee(
            'E8', working_location=self.location_none, salary_location=self.location_single,
        )
        self.assertEqual(payroll_location_ref(employee), '1')

        cc_map = build_cost_center_map(self.company, self.payroll_config, {'1'})
        self.assertEqual(cc_map.for_employee(employee), self.cc_single)

    def test_falls_back_to_working_location_when_salary_location_is_blank(self):
        employee = self._employee('E9', working_location=self.location_single)
        self.assertEqual(payroll_location_ref(employee), '1')

        cc_map = build_cost_center_map(self.company, self.payroll_config, {'1'})
        self.assertEqual(cc_map.for_employee(employee), self.cc_single)

    def test_no_location_at_all_resolves_to_nothing(self):
        employee = self._employee('E10')
        self.assertEqual(payroll_location_ref(employee), '')

        cc_map = build_cost_center_map(self.company, self.payroll_config, set())
        self.assertIsNone(cc_map.for_employee(employee))


class PinnedPayrollLocationTests(CostCenterResolutionBase):
    """
    ``pin_payroll_locations`` — HRM's record says where the pay belongs, not the snapshot.

    HRM freezes the payroll location onto each record when it is calculated. An employee moved
    to another salary location before the run is posted must still be charged to the site the
    record was calculated for.
    """

    def test_the_record_location_outranks_the_employees_current_one(self):
        employee = self._employee('E11', salary_location=self.location_none)
        employees = {'E11': employee}

        pin_payroll_locations(employees, [{'employee_id': 'E11', 'payroll_location_id': '1'}])

        self.assertEqual(payroll_location_ref(employee), '1')
        cc_map = build_cost_center_map(self.company, self.payroll_config, {'1'})
        self.assertEqual(cc_map.for_employee(employee), self.cc_single)

    def test_a_row_without_one_keeps_the_snapshot_location(self):
        employee = self._employee('E12', salary_location=self.location_single)
        employees = {'E12': employee}

        pin_payroll_locations(employees, [{'employee_id': 'E12'}])
        pin_payroll_locations(employees, [{'employee_id': 'E12', 'payroll_location_id': None}])

        self.assertEqual(payroll_location_ref(employee), '1')

    def test_pinning_is_never_saved(self):
        employee = self._employee('E13', salary_location=self.location_none)

        pin_payroll_locations({'E13': employee}, [{'employee_id': 'E13', 'payroll_location_id': '1'}])

        employee.refresh_from_db()
        self.assertEqual(employee.salary_location_id, '3')
