"""
The bank-account list HRM's payroll screens read.

This is a *contract* endpoint: HRM's bank advice letter derives the bank it is
addressed to from these rows, so a key that disappears is not a refactor, it is a
letter that goes to the branch with a blank address block. The backwards-compat case
below exists to make that impossible to do accidentally.

Called through ``APIRequestFactory`` rather than over the URL, because the real view
sits behind the HMAC ``ServiceAuthentication`` that HRM signs its calls with — the
signing is that class's business, not this payload's.
"""

from rest_framework.test import APIRequestFactory

from accounting.bank_management.models import BankAccount, BankAccountStatus
from accounting.payroll_accounting.models import PayrollAccountingConfig
from sync_consumer.hrm_payroll_views import HRMPayrollBankAccountsView

from .base import BankTreasuryBase


class HRMPayrollBankAccountsTests(BankTreasuryBase):

    def _rows(self):
        request = APIRequestFactory().get(
            '/api/sync_consumer/hrm-payroll/bank-accounts/',
            {'company_reference_id': self.company.reference_id})
        # Authentication off: the HMAC signature is ServiceAuthentication's contract
        # with HRM, not this payload's, and signing here would test that class twice
        # over while telling us nothing about the rows.
        view = HRMPayrollBankAccountsView.as_view(authentication_classes=[], permission_classes=[])
        response = view(request)
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_the_letters_bank_block_is_answerable_from_one_row(self):
        """bank, branch, city, routing and swift — what addressing a branch needs."""
        row = next(item for item in self._rows()['bank_accounts']
                   if item['account_number'] == 'ACC-001')

        self.assertEqual(row['bank_name'], 'Test Bank')
        self.assertEqual(row['bank_short'], 'TB')
        self.assertEqual(row['branch_name'], 'Main Branch')
        self.assertEqual(row['branch_city'], 'Dhaka')
        self.assertEqual(row['routing_number'], self.branch.bank_routing)
        self.assertEqual(row['swift_code'], self.bank.swift_code)

    def test_branch_name_comes_from_the_branch_not_the_typed_field(self):
        """``BankAccount.save`` overwrites the free-text field from the FK."""
        row = next(item for item in self._rows()['bank_accounts']
                   if item['account_number'] == 'ACC-001')
        self.assertEqual(row['branch_name'], self.branch.branch_name)

    def test_an_account_with_no_branch_has_no_routing_number(self):
        account = BankAccount.objects.create(
            bank=self.bank, company=self.company, branch=None,
            tagged_ledger_account=self.bank_cash, currency=self.currency,
            branch_name='Typed Branch', account_number='ACC-003',
            account_name='No Branch FK', account_type='current_account',
            address='Dhaka', city='Chattogram', zip_code='4100',
            status=BankAccountStatus.ACTIVE, created_by=self.employee)

        row = next(item for item in self._rows()['bank_accounts']
                   if item['account_number'] == account.account_number)
        self.assertEqual(row['routing_number'], '')
        self.assertEqual(row['branch_name'], 'Typed Branch')
        self.assertEqual(row['branch_city'], 'Chattogram')

    def test_every_key_hrm_already_reads_is_still_present(self):
        """Backwards-compat lock. HRM deployed against this must not lose a field."""
        payload = self._rows()
        for key in ('success', 'company_id', 'company_reference_id',
                    'default_bank_account_id', 'bank_accounts'):
            self.assertIn(key, payload)

        for key in ('id', 'bank_name', 'branch_name', 'account_name', 'account_number',
                    'account_type', 'currency', 'ledger_account_code',
                    'ledger_account_name', 'is_default'):
            self.assertIn(key, payload['bank_accounts'][0])

    def test_the_configured_payroll_account_is_marked_default(self):
        PayrollAccountingConfig.objects.update_or_create(
            company=self.company,
            defaults={'default_payroll_bank_account': self.bank_account2})

        payload = self._rows()
        self.assertEqual(payload['default_bank_account_id'], str(self.bank_account2.id))
        defaults = [row['account_number'] for row in payload['bank_accounts']
                    if row['is_default']]
        self.assertEqual(defaults, ['ACC-002'])

    def test_an_account_with_no_ledger_tagged_is_never_offered(self):
        """
        Without a tagged ledger there is no GL account to credit, so offering it
        would fail at the moment of paying rather than be absent when choosing.
        """
        BankAccount.objects.filter(pk=self.bank_account2.pk).update(
            tagged_ledger_account=None)

        numbers = [row['account_number'] for row in self._rows()['bank_accounts']]
        self.assertIn('ACC-001', numbers)
        self.assertNotIn('ACC-002', numbers)

    def test_a_closed_account_is_never_offered(self):
        BankAccount.objects.filter(pk=self.bank_account2.pk).update(
            status=BankAccountStatus.CLOSED, is_active=False)

        numbers = [row['account_number'] for row in self._rows()['bank_accounts']]
        self.assertNotIn('ACC-002', numbers)
