"""
What the payroll readiness banner promises, and what it must stop promising.

The config screen used to answer one question — "can this company post payroll" — from three
account fields and a cost-centre sweep. That was too narrow in a way that mattered: it said
"This company can post payroll to the ledger" for a company with **no bank account and no cash
account**, which cannot pay anybody. Paying people is a second voucher with its own accounts,
and having the accrual's accounts says nothing about having those.

So readiness is now two answers, not one:

  ``configured``         the accrual can post — the expense and the liability
  ``disbursement_ready`` the payment can post — the bank or cash side

They are deliberately kept apart rather than merged. A company that can accrue but has not yet
chosen a bank to pay from is a normal state mid-setup, and folding that into ``configured``
would block *approving* a run that is perfectly accruable. HRM's approval gate reads
``configured``; its disburse gate reads ``disbursement_ready``.

The blockers checked here are the ones ``resolve_bank_ledger`` and ``resolve_cash_ledger``
would raise on at posting time, so the screen cannot say "ready" for a payment those two
would then refuse.
"""

from datetime import date

from django.test import TestCase

from accounting.bank_management.models import Bank, BankAccount
from accounting.models import Account, CompanyAccountingConfig, Currency, Journal
from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.utils.config_resolver import (
    build_config_status,
    get_disbursement_blockers,
)
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

TODAY = date.today()


class ConfigStatusBase(TestCase):
    """A company that can accrue, so each test can remove exactly one thing and see it named."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='CFG01', company_name='Config Status Co', company_short_name='CSC',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        CompanyAccountingConfig.objects.create(
            company=cls.company, coa_type='SINGLE', currency=cls.currency,
        )

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb, created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.salary_expense = acc('5100', 'Basic Salary Expense', 'EXPENSE', 'DEBIT')
        cls.salary_payable = acc('2100', 'Salary Payable', 'LIABILITY', 'CREDIT')
        cls.cash_account = acc('1010', 'Cash on Hand', 'ASSET', 'DEBIT')
        cls.bank_ledger = acc('1020', 'Bank - Current', 'ASSET', 'DEBIT')

        cls.payroll_journal = Journal.objects.create(
            company=cls.company, name='Payroll Journal', category='PAYROLL',
            default_currency=cls.currency,
        )

        # One location, one cost centre, one employee — so the cost-centre sweep is satisfied
        # and never the reason a test sees `configured` as False.
        cls.location = LocationModelSnapshot.objects.create(
            reference_id='1', reference_source='hrm', location_name='Head Office',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')
        CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location, cost_center_name='Head Office CC',
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id='E1', employee_full_name='Employee One', employee_status='Active',
            company_reference_id=cls.company.reference_id, health='active',
            working_location_id=cls.location.reference_id,
        )

    def _config(self, **overrides):
        fields = {
            'company': self.company,
            'payroll_journal': self.payroll_journal,
            'basic_salary_expense': self.salary_expense,
            'salary_payable': self.salary_payable,
            'default_cash_account': self.cash_account,
        }
        fields.update(overrides)
        return PayrollAccountingConfig.objects.create(**fields)

    def _bank_account(self, tagged=True, is_active=True, number='0001'):
        """A bank account, optionally untagged.

        ``BankAccount.save()`` calls ``validate()``, which refuses an untagged account
        outright — so an untagged row cannot be created the normal way, and is reached here
        with a queryset update that bypasses ``save()``. That is not a contrivance: it is the
        only shape the untagged state exists in, whether from a row that predates the
        validation or from a direct update, and it is precisely why
        ``resolve_bank_ledger`` re-checks the tag at posting time instead of trusting it.
        """
        bank = Bank.objects.filter(company=self.company).first() or Bank.objects.create(
            company=self.company, name='Test Bank', short_name='TB',
            created_by=self.employee,
        )
        account = BankAccount.objects.create(
            company=self.company, bank=bank, account_name='Payroll Account',
            account_number=number, account_type='current_account', is_active=is_active,
            currency=self.currency, branch_name='Main', address='Dhaka', city='Dhaka',
            zip_code='1207', created_by=self.employee,
            tagged_ledger_account=self.bank_ledger,
        )
        if not tagged:
            BankAccount.objects.filter(pk=account.pk).update(tagged_ledger_account=None)
            account.refresh_from_db()
        return account


class AccrualReadinessTests(ConfigStatusBase):
    """`configured` — can the salary expense and liability reach the ledger."""

    def test_a_fully_configured_company_is_ready_for_both(self):
        status = build_config_status(self.company, self._config())

        self.assertTrue(status['configured'])
        self.assertTrue(status['disbursement_ready'])
        self.assertEqual(status['missing'], [])
        self.assertEqual(status['disbursement_blockers'], [])

    def test_a_missing_accrual_account_is_named(self):
        status = build_config_status(self.company, self._config(salary_payable=None))

        self.assertFalse(status['configured'])
        self.assertIn('salary_payable', status['missing'])

    def test_no_config_at_all_is_ready_for_neither(self):
        status = build_config_status(self.company, None)

        self.assertFalse(status['configured'])
        self.assertFalse(status['disbursement_ready'])
        self.assertTrue(status['disbursement_blockers'])

    def test_being_unable_to_pay_does_not_block_accruing(self):
        """The whole reason the two answers are separate: a run with no bank chosen yet is
        still perfectly approvable, and merging them would block that."""
        status = build_config_status(self.company, self._config(default_cash_account=None))

        self.assertTrue(status['configured'])
        self.assertFalse(status['disbursement_ready'])


class DisbursementReadinessTests(ConfigStatusBase):
    """`disbursement_ready` — can the payment side reach the ledger."""

    def test_a_default_cash_account_is_enough_to_pay(self):
        self.assertEqual(
            get_disbursement_blockers(self.company, self._config()), [],
        )

    def test_a_default_bank_account_is_enough_to_pay(self):
        config = self._config(
            default_cash_account=None, default_payroll_bank_account=self._bank_account(),
        )

        self.assertEqual(get_disbursement_blockers(self.company, config), [])

    def test_nothing_to_pay_from_is_a_blocker(self):
        """The case that used to read 'This company can post payroll to the ledger'."""
        config = self._config(default_cash_account=None)

        blockers = get_disbursement_blockers(self.company, config)

        self.assertEqual(len(blockers), 1)
        self.assertIn('no account to pay from', blockers[0])

    def test_an_untagged_default_bank_account_is_a_blocker_and_says_so(self):
        """Configured but unpostable — worse than unset, because the screen looks complete."""
        config = self._config(
            default_cash_account=None,
            default_payroll_bank_account=self._bank_account(tagged=False),
        )

        blockers = get_disbursement_blockers(self.company, config)

        self.assertTrue(any('no tagged ledger account' in b for b in blockers))

    def test_an_untagged_default_still_reports_only_that_when_another_bank_is_pickable(self):
        """Two separate facts: the default is broken, but the payment screen has an answer."""
        self._bank_account(number='0002')
        config = self._config(
            default_cash_account=None,
            default_payroll_bank_account=self._bank_account(tagged=False, number='0003'),
        )

        blockers = get_disbursement_blockers(self.company, config)

        self.assertEqual(len(blockers), 1)
        self.assertIn('no tagged ledger account', blockers[0])

    def test_no_default_but_a_pickable_bank_account_is_not_a_blocker(self):
        """A default being unset is not a blocker — a disbursement may name its own account."""
        self._bank_account()
        config = self._config(default_cash_account=None)

        self.assertEqual(get_disbursement_blockers(self.company, config), [])

    def test_an_untagged_bank_account_does_not_count_as_pickable(self):
        """Offering it on the payment screen would only move the failure later."""
        self._bank_account(tagged=False)
        config = self._config(default_cash_account=None)

        blockers = get_disbursement_blockers(self.company, config)

        self.assertEqual(len(blockers), 1)
        self.assertIn('no account to pay from', blockers[0])

    def test_an_inactive_bank_account_does_not_count_as_pickable(self):
        self._bank_account(is_active=False)
        config = self._config(default_cash_account=None)

        self.assertTrue(get_disbursement_blockers(self.company, config))

    def test_another_companys_bank_account_does_not_count_as_pickable(self):
        """The lookup is company-scoped for the same reason `resolve_bank_ledger` is."""
        other = CompanyModelSnapShot.objects.create(
            reference_id='CFG02', company_name='Other Co', company_short_name='OC',
        )
        other_currency = Currency.objects.create(
            company=other, code='USD', name='Dollar', symbol='$', precision=2,
        )
        other_ledger = Account.objects.create(
            company=other, code='1020', name='Bank', account_type='ASSET',
            normal_balance='DEBIT', created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM',
        )
        other_employee = EmployeeModelSnapshot.objects.create(
            employee_id='E2', employee_full_name='Employee Two', employee_status='Active',
            company_reference_id=other.reference_id, health='active',
        )
        BankAccount.objects.create(
            company=other, account_name='Theirs', account_number='9999',
            account_type='current_account', is_active=True, currency=other_currency,
            branch_name='Main', address='Dhaka', city='Dhaka', zip_code='1207',
            created_by=other_employee, tagged_ledger_account=other_ledger,
            bank=Bank.objects.create(
                company=other, name='Other Bank', short_name='OB',
                created_by=other_employee,
            ),
        )
        config = self._config(default_cash_account=None)

        self.assertTrue(get_disbursement_blockers(self.company, config))

    def test_the_detail_line_mentions_disbursement_when_it_is_blocked(self):
        status = build_config_status(self.company, self._config(default_cash_account=None))

        self.assertIn('disbursed', status['detail'])
