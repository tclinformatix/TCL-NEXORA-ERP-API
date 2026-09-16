"""
The cheque-book picker must not offer a book drawn on a closed bank account.

Closing a bank account does not close its cheque books: the books stay ACTIVE with leaves
still unused, because nothing walks them when the account is deactivated. The picker filtered
on the *book's* status alone, so those books stayed on offer — and a disbursement paid from
one credits a closed account's ledger.

The sibling picker never had the problem: ``HRMPayrollBankAccountsView`` filters
``is_active``. So the two lists disagreed, and a book could name an account the account list
would not show. That is what these pin — on a real company it was 20 of 117 books.

The "no free leaf" exclusion is pinned alongside it, because both rest on the same rule the
endpoint states for itself: a picker that offers something which cannot be chosen is a worse
answer than a short list.
"""

from django.test import TestCase
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from accounting.bank_management.models import Bank, BankAccount
from accounting.cheque_management.models import (
    ChequeBook, ChequeBookStatus, ChequeLeaf, ChequeLeafStatus,
)
from accounting.models import Account, Currency
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from sync_consumer.hrm_payroll_views import HRMPayrollChequeBooksView


class ChequeBookPickerTests(TestCase):
    """One company, one live account and one closed one, a book on each."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='CBP01', company_name='Cheque Picker Co', company_short_name='CPC',
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='BDT', precision=2,
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id='CB1', employee_full_name='Nadia Karim', employee_status='Active',
            company_reference_id=cls.company.reference_id,
        )
        cls.bank = Bank.objects.create(
            company=cls.company, name='Trust Bank Ltd', short_name='TBL',
            created_by=cls.employee,
        )

        cls.live_account = cls._account('0210014001', '1020', 'Bank - Live')
        cls.closed_account = cls._account(
            '0210014002', '1021', 'Bank - Closed', is_active=False,
        )

        cls.live_book = cls._book(cls.live_account, 'CB-LIVE')
        cls.closed_book = cls._book(cls.closed_account, 'CB-CLOSED')

    @classmethod
    def _account(cls, number, code, name, is_active=True):
        ledger = Account.objects.create(
            company=cls.company, code=code, name=name, account_type='ASSET',
            normal_balance='DEBIT',
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        return BankAccount.objects.create(
            bank=cls.bank, company=cls.company, tagged_ledger_account=ledger,
            currency=cls.currency, branch_name='Gulshan', account_number=number,
            address='Dhaka', city='Dhaka', zip_code='1212', created_by=cls.employee,
            is_active=is_active,
        )

    @classmethod
    def _book(cls, account, number, leaves=2):
        book = ChequeBook.objects.create(
            bank_account=account, cheque_book_no=number, status=ChequeBookStatus.ACTIVE,
            first_page_number=1, last_page_number=50,
        )
        for n in range(1, leaves + 1):
            ChequeLeaf.objects.create(
                cheque_book=book, cheque_page_number=str(n), numeric_number=n,
                status=ChequeLeafStatus.AVAILABLE,
            )
        return book

    def _offered(self, **params):
        view = HRMPayrollChequeBooksView.as_view(
            authentication_classes=[], permission_classes=[AllowAny],
        )
        query = {'company_reference_id': 'CBP01'}
        query.update(params)
        response = view(APIRequestFactory().get('/cheque-books/', query))
        self.assertEqual(response.status_code, 200, response.data)
        return {row['cheque_book_no'] for row in response.data['cheque_books']}

    def test_a_book_on_a_live_account_is_offered(self):
        self.assertIn('CB-LIVE', self._offered())

    def test_a_book_on_a_closed_account_is_not_offered(self):
        self.assertNotIn(
            'CB-CLOSED', self._offered(),
            'a cheque drawn here would credit a closed account',
        )

    def test_the_book_being_active_does_not_rescue_a_closed_account(self):
        # The exact shape of the live defect: nothing marks the book when the account goes.
        self.closed_book.refresh_from_db()
        self.assertEqual(self.closed_book.status, ChequeBookStatus.ACTIVE)
        self.assertFalse(self.closed_account.is_active)

        self.assertNotIn('CB-CLOSED', self._offered())

    def test_narrowing_to_one_account_still_works(self):
        self.assertEqual(
            self._offered(bank_account_id=str(self.live_account.id)), {'CB-LIVE'},
        )

    def test_a_book_with_no_free_leaf_is_left_out(self):
        spent = self._book(self.live_account, 'CB-SPENT', leaves=0)

        self.assertNotIn(spent.cheque_book_no, self._offered())
