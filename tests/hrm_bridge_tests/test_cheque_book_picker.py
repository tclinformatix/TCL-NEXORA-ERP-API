"""
The cheque-book picker offers only books a cheque can actually be written from, and posting
refuses the rest.

Choosing "Drawn On" narrows the list to that account's books. With no account chosen, every
drawable book is offered and picking one settles the account.

Closing a bank account does not close its cheque books: the books stay ACTIVE with leaves
still unused, because nothing walks them when the account is deactivated. The picker filtered
on the *book's* status alone, so those books stayed on offer — and a disbursement paid from
one credits a closed account's ledger.

``HRMPayrollBankAccountsView`` offers only accounts that are active, in ACTIVE status and
tagged to a ledger, so the book list disagreed with it — a book could name an account the
account list would not show. On a real company it was 20 of 117 books. Both now use
``drawable_cheque_books``, and so does the posting guard, because the picker hiding a book
does not stop a page opened earlier, or a direct call, from sending one.

The "no free leaf" exclusion is pinned alongside it, because both rest on the same rule the
endpoint states for itself: a picker that offers something which cannot be chosen is a worse
answer than a short list.
"""

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from accounting.bank_management.models import Bank, BankAccount, BankAccountStatus
from accounting.cheque_management.models import (
    ChequeBook, ChequeBookStatus, ChequeLeaf, ChequeLeafStatus,
)
from accounting.models import Account, Currency
from accounting.payroll_accounting.utils.payment_mechanism import cheque_book_bank_account_id
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from sync_consumer.hrm_payroll_views import HRMPayrollChequeBooksView


class ChequeBookFixture(TestCase):
    """One company: a live account with two books, a deactivated one, and a dormant one."""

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

        # Still is_active, but dormant — the case filtering on is_active alone let through.
        cls.dormant_account = cls._account('0210014003', '1022', 'Bank - Dormant')
        cls.dormant_account.status = BankAccountStatus.DORMANT
        cls.dormant_account.save(update_fields=['status'])

        cls.live_book = cls._book(cls.live_account, 'CB-LIVE')
        cls.second_live_book = cls._book(cls.live_account, 'CB-LIVE-2')
        cls.closed_book = cls._book(cls.closed_account, 'CB-CLOSED')
        cls.dormant_book = cls._book(cls.dormant_account, 'CB-DORMANT')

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


class ChequeBookPickerTests(ChequeBookFixture):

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

    def test_a_book_on_a_dormant_account_is_not_offered(self):
        self.assertNotIn('CB-DORMANT', self._offered())

    def test_choosing_drawn_on_lists_only_that_accounts_books(self):
        self.assertEqual(
            self._offered(bank_account_id=str(self.live_account.id)),
            {'CB-LIVE', 'CB-LIVE-2'},
        )

    def test_choosing_a_closed_account_offers_nothing(self):
        self.assertEqual(self._offered(bank_account_id=str(self.closed_account.id)), set())

    def test_a_book_with_no_free_leaf_is_left_out(self):
        spent = self._book(self.live_account, 'CB-SPENT', leaves=0)

        self.assertNotIn(spent.cheque_book_no, self._offered())


class ChequeBookPostingGuardTests(ChequeBookFixture):
    """Posting applies the picker's rule, so a stale page or a direct call cannot bypass it."""

    def test_a_drawable_book_resolves_to_its_account(self):
        self.assertEqual(
            str(cheque_book_bank_account_id(self.company, self.live_book.id)),
            str(self.live_account.id),
        )

    def test_a_book_on_a_deactivated_account_is_refused_and_says_why(self):
        with self.assertRaises(ValidationError) as ctx:
            cheque_book_bank_account_id(self.company, self.closed_book.id)
        message = str(ctx.exception)
        self.assertIn('CB-CLOSED', message)
        self.assertIn('deactivated', message)
        self.assertIn('Nothing was posted', message)

    def test_a_book_on_a_dormant_account_is_refused_and_says_why(self):
        with self.assertRaises(ValidationError) as ctx:
            cheque_book_bank_account_id(self.company, self.dormant_book.id)
        self.assertIn('dormant', str(ctx.exception))

    def test_a_closed_book_is_refused_and_says_why(self):
        self.second_live_book.status = ChequeBookStatus.CLOSED
        self.second_live_book.save(update_fields=['status'])
        with self.assertRaises(ValidationError) as ctx:
            cheque_book_bank_account_id(self.company, self.second_live_book.id)
        self.assertIn('the book itself is closed', str(ctx.exception))
