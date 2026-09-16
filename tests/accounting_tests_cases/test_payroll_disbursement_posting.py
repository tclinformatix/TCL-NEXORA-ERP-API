"""
Tests for ``post_payroll_disbursement`` — the salary payment voucher.

Three behaviours are pinned here:

* **One funding line.** The bank or cash credit used to be split per employee cost centre,
  so a batch spanning four sites withdrew "four times" from one account. The payable debits
  keep each employee's cost centre (they clear what the accrual raised per cost centre); the
  credit is one line per funding source, on the Treasury default cost centre.
* **The cheque book decides the bank.** A disburser picks a book; the book belongs to one
  account. A named account that is not the book's is refused rather than posted.
* **Exception cheques use their own book.** Employees an override moved onto cheque are
  written from the exception block, one cheque each, not from the batch's cheque block.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.bank_management.models import Bank, BankAccount, TreasuryAccountingConfig
from accounting.cheque_management.models import ChequeBook
from accounting.models import (
    Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal,
)
from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.utils.payroll_disbursement_posting_service import (
    CHEQUE_PER_EMPLOYEE,
    _cheque_bank_account_id,
    _cheque_cost_center,
    cheque_config_for,
    post_payroll_disbursement,
)
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

TODAY = date.today()


class PayrollDisbursementBase(TestCase):
    """One company, two locations with a cost centre each, a bank account and a default CC."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='DSB01', company_name='Disbursement Test Co', company_short_name='DTC',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        CompanyAccountingConfig.objects.create(
            company=cls.company, coa_type='SINGLE', currency=cls.currency,
        )

        cls.cc_type = CostCenterType.objects.create(company=cls.company, type_name='General')

        cls.location_a = LocationModelSnapshot.objects.create(
            reference_id='20', reference_source='hrm', location_name='Head Office',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_a = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_a, cost_center_name='Head Office CC',
        )
        cls.location_b = LocationModelSnapshot.objects.create(
            reference_id='21', reference_source='hrm', location_name='Site B',
            company_reference_id=cls.company.reference_id, health='active',
        )
        cls.cc_b = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_location=cls.location_b, cost_center_name='Site B CC',
        )
        cls.cc_treasury = CostCenter.objects.create(
            company=cls.company, cost_center_type=cls.cc_type,
            cost_center_name='Treasury Default CC',
        )

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb,
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.salary_payable = acc('2100', 'Salary Payable', 'LIABILITY', 'CREDIT')
        cls.bank_ledger = acc('1020', 'Bank - Payroll', 'ASSET', 'DEBIT')
        cls.other_bank_ledger = acc('1021', 'Bank - Operating', 'ASSET', 'DEBIT')

        cls.disbursement_journal = Journal.objects.create(
            company=cls.company, name='Disbursement Journal', category='BANK',
            default_currency=cls.currency,
        )

        cls.config = PayrollAccountingConfig.objects.create(
            company=cls.company,
            disbursement_journal=cls.disbursement_journal,
            salary_payable=cls.salary_payable,
        )
        TreasuryAccountingConfig.objects.create(
            company=cls.company, default_cost_center=cls.cc_treasury,
        )

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )

        cls.emp1 = cls._employee('D1', 'Ayesha Rahman', cls.location_a)
        cls.emp2 = cls._employee('D2', 'Bashir Uddin', cls.location_b)

        cls.bank = Bank.objects.create(
            company=cls.company, name='Trust Bank Ltd', short_name='TBL', created_by=cls.emp1,
        )
        cls.bank_account = cls._bank_account('0210014001', cls.bank_ledger)
        cls.other_bank_account = cls._bank_account('0210014002', cls.other_bank_ledger)
        cls.cheque_book = ChequeBook.objects.create(
            bank_account=cls.bank_account, cheque_book_no='CB-1',
            first_page_number=1, last_page_number=50, total_pages=50,
        )

    @classmethod
    def _employee(cls, employee_id, name, location):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name,
            employee_status='Active', company_reference_id=cls.company.reference_id,
            working_location_id=location.reference_id,
        )

    @classmethod
    def _bank_account(cls, number, ledger):
        return BankAccount.objects.create(
            bank=cls.bank, company=cls.company, tagged_ledger_account=ledger,
            currency=cls.currency, branch_name='Gulshan', account_number=number,
            address='Dhaka', city='Dhaka', zip_code='1212', created_by=cls.emp1,
        )


class OneFundingLineTests(PayrollDisbursementBase):

    def test_a_batch_across_two_locations_credits_the_bank_once(self):
        entry, total = post_payroll_disbursement(
            company=self.company,
            payload={
                'payroll_run_id': 'RUN-D1',
                'batch_seq': 'batch-1',
                'run_label': 'August 2026 Payroll',
                'payment_date': TODAY.isoformat(),
                'erp_bank_account_id': str(self.bank_account.pk),
                'employees': [
                    {'employee_id': 'D1', 'net_salary': '30000', 'payment_method': 'BANK'},
                    {'employee_id': 'D2', 'net_salary': '20000', 'payment_method': 'BANK'},
                ],
            },
        )

        self.assertEqual(total, Decimal('50000.00'))

        credits = entry.lines.filter(account=self.bank_ledger)
        self.assertEqual(credits.count(), 1, 'the withdrawal is one line, not one per site')
        credit = credits.get()
        self.assertEqual(credit.credit, Decimal('50000.00'))
        self.assertEqual(credit.cost_center_id, self.cc_treasury.pk)

        debits = entry.lines.filter(account=self.salary_payable)
        self.assertEqual(
            {(line.cost_center_id, line.debit) for line in debits},
            {(self.cc_a.pk, Decimal('30000.00')), (self.cc_b.pk, Decimal('20000.00'))},
            'the payable still clears per employee cost centre',
        )


class ChequeBookDecidesTheBankTests(PayrollDisbursementBase):

    def test_the_book_supplies_the_account_when_none_is_named(self):
        bank_id = _cheque_bank_account_id(
            self.company, {'cheque_book_id': str(self.cheque_book.pk)}, None, {},
        )
        self.assertEqual(bank_id, str(self.bank_account.pk))

    def test_naming_the_books_own_account_is_accepted(self):
        bank_id = _cheque_bank_account_id(
            self.company, {'cheque_book_id': str(self.cheque_book.pk)},
            str(self.bank_account.pk), {},
        )
        self.assertEqual(bank_id, str(self.bank_account.pk))

    def test_a_named_account_that_is_not_the_books_is_refused(self):
        with self.assertRaises(ValidationError):
            _cheque_bank_account_id(
                self.company, {'cheque_book_id': str(self.cheque_book.pk)},
                str(self.other_bank_account.pk), {},
            )

    def test_an_unknown_book_is_refused(self):
        with self.assertRaises(ValidationError):
            _cheque_bank_account_id(
                self.company, {'cheque_book_id': '00000000-0000-0000-0000-000000000000'},
                None, {},
            )


class ConsolidatedChequeCostCenterTests(PayrollDisbursementBase):
    """A consolidated cheque is the funding line's instrument, so it books where that line does."""

    def test_with_nothing_named_it_uses_the_funding_cost_center(self):
        self.assertEqual(_cheque_cost_center({}, self.cc_treasury), self.cc_treasury)

    def test_a_named_cost_center_wins(self):
        self.assertEqual(
            _cheque_cost_center({'erp_cost_center_id': str(self.cc_b.pk)}, self.cc_treasury),
            self.cc_b,
        )

    def test_an_unknown_named_cost_center_is_refused(self):
        with self.assertRaises(ValidationError):
            _cheque_cost_center(
                {'erp_cost_center_id': '00000000-0000-0000-0000-000000000000'},
                self.cc_treasury,
            )


class ExceptionChequeConfigTests(TestCase):

    PAYLOAD = {
        'cheque': {'mode': 'CONSOLIDATED', 'cheque_book_id': 'BATCH-BOOK', 'payee_name': 'Bank'},
        'exception_cheque': {'cheque_book_id': 'EXC-BOOK', 'payee_name': 'Should not survive'},
    }

    def test_exceptions_are_written_from_the_exception_book_one_each(self):
        config = cheque_config_for(self.PAYLOAD, True)
        self.assertEqual(config['cheque_book_id'], 'EXC-BOOK')
        self.assertEqual(config['mode'], CHEQUE_PER_EMPLOYEE)
        self.assertEqual(config['payee_name'], '')

    def test_the_batch_keeps_its_own_block(self):
        self.assertEqual(cheque_config_for(self.PAYLOAD, False)['cheque_book_id'], 'BATCH-BOOK')

    def test_an_exception_with_no_block_of_its_own_falls_back_to_the_batch(self):
        payload = {'cheque': self.PAYLOAD['cheque']}
        self.assertEqual(cheque_config_for(payload, True)['cheque_book_id'], 'BATCH-BOOK')
