"""
The voucher-status read HRM reconciles its own records against.

HRM stores a voucher's status at the moment it posts one, which is the moment that
status is *least* likely to be final: a payroll voucher is raised SUBMITTED and posted
by a finance user days later, here, with nothing sent back. Without this endpoint HRM's
payroll run page reported "awaiting posting" for a voucher that had been in the ledger
for weeks, and no amount of reloading fixed it.

Called through ``APIRequestFactory`` with authentication off, for the same reason as the
bank-accounts tests: the HMAC signature is ``ServiceAuthentication``'s contract with HRM,
not this payload's.
"""

from datetime import date

from rest_framework.test import APIRequestFactory

from accounting.models import JournalEntry
from snapshot.models import CompanyModelSnapShot
from sync_consumer.hrm_payroll_views import HRMPayrollVoucherStatusView

from .base import BankTreasuryBase


class HRMPayrollVoucherStatusTests(BankTreasuryBase):

    def setUp(self):
        self.entry = JournalEntry.objects.create(
            company=self.company, journal=self.bank_journal, date=date.today(),
            period=self.period, currency=self.currency,
            doc_no='JV-2027-000013', status='SUBMITTED')

    def _get(self, ids, company_reference_id=None, view=None):
        request = APIRequestFactory().get(
            '/api/sync_consumer/hrm-payroll/voucher-status/',
            {'company_reference_id': company_reference_id or self.company.reference_id,
             'journal_entry_ids': ids})
        response = (view or HRMPayrollVoucherStatusView).as_view(
            authentication_classes=[], permission_classes=[])(request)
        return response

    def _rows(self, ids):
        response = self._get(ids)
        self.assertEqual(response.status_code, 200)
        return {row['journal_entry_id']: row for row in response.data['vouchers']}

    def test_it_reports_the_status_the_voucher_actually_has(self):
        rows = self._rows(str(self.entry.pk))
        row = rows[str(self.entry.pk)]
        self.assertEqual(row['status'], 'SUBMITTED')
        self.assertEqual(row['voucher_no'], 'JV-2027-000013')

    def test_posting_in_erp_is_visible_on_the_next_read(self):
        """The whole point: HRM asks again and learns what changed."""
        self.assertEqual(self._rows(str(self.entry.pk))[str(self.entry.pk)]['status'],
                         'SUBMITTED')

        JournalEntry.objects.filter(pk=self.entry.pk).update(status='POSTED')

        self.assertEqual(self._rows(str(self.entry.pk))[str(self.entry.pk)]['status'],
                         'POSTED')

    def test_several_vouchers_are_answered_in_one_call(self):
        second = JournalEntry.objects.create(
            company=self.company, journal=self.bank_journal, date=date.today(),
            period=self.period, currency=self.currency,
            doc_no='JV-2027-000014', status='POSTED')

        rows = self._rows(f'{self.entry.pk},{second.pk}')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[str(second.pk)]['status'], 'POSTED')

    def test_another_companys_voucher_is_not_readable(self):
        """Scoped to the company, so a guessed uuid reveals nothing."""
        other = CompanyModelSnapShot.objects.create(
            reference_id='BT99', company_name='Other Co', company_short_name='OC')

        response = self._get(str(self.entry.pk), company_reference_id=other.reference_id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vouchers'], [])

    def test_an_unknown_id_is_absent_rather_than_an_error(self):
        """A voucher deleted in ERP is something HRM has to survive being told about."""
        rows = self._rows('c0ffee00-0000-4000-8000-0000000000ff')
        self.assertEqual(rows, {})

    def test_a_malformed_id_does_not_blow_up_the_call(self):
        """HRM may hold a blank or junk id for a voucher whose posting failed."""
        response = self._get(f'not-a-uuid,,{self.entry.pk}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['vouchers']), 1)

    def test_no_ids_returns_nothing_rather_than_every_voucher(self):
        response = self._get('')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vouchers'], [])

    def test_an_unknown_company_is_refused(self):
        response = self._get(str(self.entry.pk), company_reference_id='NOPE')
        self.assertEqual(response.status_code, 400)
