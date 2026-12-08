"""
Choosing which cheque page a payroll cheque is written on.

HRM's disburse window lets the disburser pick the page — one for a consolidated cheque, one
per employee otherwise — instead of always taking the book's next free leaf. Pinned here:

* the leaves endpoint lists a book's free pages, in page order;
* ``chosen_cheque_leaf`` refuses a page from another book, or one already used or voided;
* ``issue_cheque`` writes on the chosen leaf, numbered by it, and leaves the next free one
  alone;
* ``post_payroll_disbursement`` hands each cheque its chosen page, falls back to the next
  free leaf for anyone not named, and refuses one page chosen twice.
"""

from unittest import mock

from django.core.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from accounting.cheque_management.models import ChequeLeaf, ChequeLeafStatus
from accounting.models import Journal
from accounting.payroll_accounting.utils import payment_mechanism
from accounting.payroll_accounting.utils.payment_mechanism import chosen_cheque_leaf
from accounting.payroll_accounting.utils.payroll_disbursement_posting_service import (
    post_payroll_disbursement,
)
from sync_consumer.hrm_payroll_views import HRMPayrollChequeLeavesView

from .test_payroll_disbursement_posting import TODAY, PayrollDisbursementBase

POSTING = 'accounting.payroll_accounting.utils.payroll_disbursement_posting_service.issue_cheque'
# The allocation rows need a real cheque; these tests stub the cheque out.
ALLOCATE = 'accounting.payroll_accounting.utils.payroll_disbursement_posting_service._allocate_cheque'


class _LeafFixture(PayrollDisbursementBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.leaves = [
            ChequeLeaf.objects.create(
                cheque_book=cls.cheque_book, cheque_page_number=f'CB{n}', numeric_number=n,
                status=ChequeLeafStatus.AVAILABLE)
            for n in (1, 2, 3, 4)
        ]
        cls.leaves[1].status = ChequeLeafStatus.USED
        cls.leaves[1].save(update_fields=['status'])

        from accounting.cheque_management.models import ChequeBook
        cls.other_book = ChequeBook.objects.create(
            bank_account=cls.bank_account, cheque_book_no='CB-2',
            first_page_number=1, last_page_number=10, total_pages=10,
        )
        cls.other_leaf = ChequeLeaf.objects.create(
            cheque_book=cls.other_book, cheque_page_number='X1', numeric_number=1,
            status=ChequeLeafStatus.AVAILABLE)

    def setUp(self):
        self.cheque_journal = Journal.objects.create(
            company=self.company, name='Cheque Payment Voucher', category='BANK',
            default_currency=self.currency,
        )
        self.config.cheque_payment_journal = self.cheque_journal
        self.config.save()

    def _pay(self, cheque, employees=('D1', 'D2'), batch='leaf'):
        return post_payroll_disbursement(
            company=self.company,
            payload={
                'payroll_run_id': 'LEAF-1', 'batch_seq': batch,
                'payment_date': TODAY.isoformat(),
                'erp_bank_account_id': str(self.bank_account.pk),
                'cheque': {'cheque_book_id': str(self.cheque_book.pk), **cheque},
                'employees': [
                    {'employee_id': code, 'net_salary': '100', 'payment_method': 'CHEQUE'}
                    for code in employees
                ],
            },
        )


class ChequeLeavesEndpointTests(_LeafFixture):

    def _get(self, **params):
        view = HRMPayrollChequeLeavesView.as_view(
            authentication_classes=[], permission_classes=[AllowAny])
        query = {'company_reference_id': self.company.reference_id, **params}
        return view(APIRequestFactory().get('/cheque-leaves/', query))

    def test_lists_only_free_pages_in_page_order(self):
        response = self._get(cheque_book_id=str(self.cheque_book.pk))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row['cheque_page_number'] for row in response.data['leaves']],
                         ['CB1', 'CB3', 'CB4'])

    def test_requires_a_book(self):
        self.assertEqual(self._get().status_code, 400)

    def test_refuses_a_book_of_another_company(self):
        response = self._get(cheque_book_id='00000000-0000-0000-0000-000000000000')
        self.assertEqual(response.status_code, 400)


class ChosenLeafValidationTests(_LeafFixture):

    def test_a_free_page_of_the_book_is_accepted(self):
        leaf = chosen_cheque_leaf(self.cheque_book.pk, self.leaves[2].pk)
        self.assertEqual(leaf.cheque_page_number, 'CB3')

    def test_a_page_from_another_book_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'not the book'):
            chosen_cheque_leaf(self.cheque_book.pk, self.other_leaf.pk)

    def test_a_used_page_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'Pick another page'):
            chosen_cheque_leaf(self.cheque_book.pk, self.leaves[1].pk)

    def test_a_missing_page_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'does not exist'):
            chosen_cheque_leaf(self.cheque_book.pk, 999999)


class IssueChequeOnChosenLeafTests(_LeafFixture):
    """``issue_cheque`` hands create_cheque the chosen leaf, numbered by it."""

    def _issue(self, **kwargs):
        funding = mock.Mock()
        funding.bank_account = self.bank_account
        project = mock.Mock(pk=1)
        with mock.patch(
            'accounting.cheque_management.utils.cheque_service.ChequeService'
        ) as service_cls:
            service = service_cls.return_value
            payment_mechanism.issue_cheque(
                company=self.company, funding=funding, entry=mock.Mock(), amount='100',
                cheque_date=TODAY, journal=self.cheque_journal, cost_center=self.cc_a,
                control_account=self.salary_payable, project=project,
                cheque_book_id=str(self.cheque_book.pk), **kwargs)
        return service.create_cheque.call_args.args[0]

    def test_the_chosen_leaf_is_written_on_and_numbers_the_cheque(self):
        payload = self._issue(cheque_leaf_id=self.leaves[3].pk, cheque_number='IGNORED')
        self.assertEqual(payload['cheque_leaf'], self.leaves[3].pk)
        self.assertEqual(payload['cheque_number'], 'CB4')

    def test_without_a_leaf_the_next_free_page_is_left_to_create_cheque(self):
        payload = self._issue()
        self.assertNotIn('cheque_leaf', payload)
        self.assertIsNone(payload['cheque_number'])

    def test_a_used_leaf_is_refused_before_anything_is_written(self):
        with self.assertRaises(ValidationError):
            self._issue(cheque_leaf_id=self.leaves[1].pk)


class PayrollPostingLeafChoiceTests(_LeafFixture):

    def test_a_consolidated_cheque_gets_its_chosen_page(self):
        with mock.patch(POSTING) as issue, mock.patch(ALLOCATE):
            self._pay({'mode': 'CONSOLIDATED', 'cheque_leaf_id': self.leaves[2].pk})
        issue.assert_called_once()
        self.assertEqual(issue.call_args.kwargs['cheque_leaf_id'], self.leaves[2].pk)

    def test_each_employee_gets_their_own_page(self):
        assignments = {'D1': self.leaves[3].pk, 'D2': self.leaves[0].pk}
        with mock.patch(POSTING) as issue:
            self._pay({'mode': 'PER_EMPLOYEE', 'leaf_assignments': assignments})
        by_payee = {call.kwargs['payee_name']: call.kwargs['cheque_leaf_id']
                    for call in issue.call_args_list}
        self.assertEqual(by_payee['Ayesha Rahman'], self.leaves[3].pk)
        self.assertEqual(by_payee['Bashir Uddin'], self.leaves[0].pk)

    def test_anyone_not_named_falls_back_to_the_next_free_page(self):
        with mock.patch(POSTING) as issue:
            self._pay({'mode': 'PER_EMPLOYEE', 'leaf_assignments': {'D1': self.leaves[2].pk}})
        leaves = sorted((call.kwargs['cheque_leaf_id'] for call in issue.call_args_list),
                        key=lambda value: (value is not None, value))
        self.assertEqual(leaves, [None, self.leaves[2].pk])

    def test_no_choice_at_all_is_the_old_behaviour(self):
        with mock.patch(POSTING) as issue, mock.patch(ALLOCATE):
            self._pay({'mode': 'CONSOLIDATED'})
        self.assertIsNone(issue.call_args.kwargs['cheque_leaf_id'])

    def test_one_page_chosen_twice_is_refused(self):
        same = self.leaves[0].pk
        with mock.patch(POSTING) as issue, \
                self.assertRaisesMessage(ValidationError, 'more than one employee'):
            self._pay({'mode': 'PER_EMPLOYEE', 'leaf_assignments': {'D1': same, 'D2': same}})
        issue.assert_not_called()


class AdvancePostingLeafChoiceTests(_LeafFixture):
    """A salary advance cheque, alone or in a batch, is written on its chosen page."""

    ISSUE = 'accounting.payroll_accounting.utils.payment_mechanism.issue_cheque'

    def setUp(self):
        super().setUp()
        from accounting.models import Account
        self.config.employee_advance = Account.objects.create(
            company=self.company, code='1300', name='Employee Advance', account_type='ASSET',
            normal_balance='DEBIT', created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM',
        )
        self.config.save()

    def _item(self, pk, employee_id, leaf=None):
        return {
            'advance_disbursement_id': pk, 'employee_id': employee_id, 'amount': '100',
            'disbursement_date': TODAY.isoformat(), 'payment_method': 'CHEQUE',
            'erp_bank_account_id': str(self.bank_account.pk),
            'cheque': {'cheque_book_id': str(self.cheque_book.pk),
                       **({'cheque_leaf_id': str(leaf.pk)} if leaf else {})},
        }

    def _post(self, *items):
        from accounting.payroll_accounting.utils import employee_advance_posting_service as svc
        with mock.patch(self.ISSUE) as issue:
            if len(items) == 1:
                svc.post_employee_advance_disbursement(company=self.company, payload=items[0])
            else:
                svc.post_employee_advance_disbursement_batch(company=self.company, payload={
                    'disbursement_date': TODAY.isoformat(), 'payment_method': 'CHEQUE',
                    'erp_bank_account_id': str(self.bank_account.pk),
                    'cheque': {'cheque_book_id': str(self.cheque_book.pk)},
                    'items': list(items),
                })
        return [call.kwargs['cheque_leaf_id'] for call in issue.call_args_list]

    def test_a_single_advance_gets_its_chosen_page(self):
        self.assertEqual(self._post(self._item('a1', 'D1', self.leaves[2])),
                         [str(self.leaves[2].pk)])

    def test_no_choice_takes_the_next_free_page(self):
        self.assertEqual(self._post(self._item('a1', 'D1')), [None])

    def test_chosen_pages_are_written_before_automatic_ones(self):
        self.assertEqual(
            self._post(self._item('a1', 'D1'), self._item('a2', 'D2', self.leaves[0])),
            [str(self.leaves[0].pk), None])

    def test_one_page_chosen_twice_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'more than one item'):
            self._post(self._item('a1', 'D1', self.leaves[0]),
                       self._item('a2', 'D2', self.leaves[0]))
