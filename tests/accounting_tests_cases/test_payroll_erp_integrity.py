"""
ERP's side of keeping payroll in step with HRM:

- an accrual cannot come off the books while money paid against it still stands,
- ``run-vouchers`` lists everything ERP holds for one HRM run,
- ``cost-center-coverage`` checks a run's own employees, leavers included,
- the payroll endpoints pair with one HRM database and refuse any other.
"""

import uuid

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from accounting.models import JournalEntry
from accounting.payroll_accounting.utils.posting_reversal_service import (
    assert_accrual_reversible, reverse_payroll_voucher,
)
from sync_consumer import instance_pairing
from sync_consumer.hrm_payroll_views import (
    HRMPayrollCostCenterCoverageView, HRMPayrollRunVouchersView, _parse_payroll_key,
)
from sync_consumer.models import IntegrationIdentity

from .test_payroll_accrual_posting import PayrollAccrualBase

factory = APIRequestFactory()


def _open(view_class):
    """The view without HMAC: these tests are about what it answers, not who may ask."""
    return view_class.as_view(authentication_classes=[], permission_classes=[AllowAny])


class PayrollErpIntegrityTests(PayrollAccrualBase):

    RUN = '901'

    def _accrue(self):
        entry, _ = self._post([self._row('A1'), self._row('A2')], run_id=self.RUN)
        return entry

    def _disbursement(self, accrual, batch='b1', status='SUBMITTED'):
        copy = JournalEntry.objects.get(pk=accrual.pk)
        copy.pk = uuid.uuid4()
        copy._state.adding = True
        copy.doc_no = f'CPV-{batch}'
        copy.external_id = f'PAYROLL_DISB:{self.RUN}:{batch}'
        copy.status = status
        copy.save()
        return copy

    # ------------------------------------------------------------- reversal guard

    def test_an_accrual_with_a_live_disbursement_cannot_be_reversed_or_archived(self):
        accrual = self._accrue()
        disbursement = self._disbursement(accrual)
        with self.assertRaises(ValidationError) as caught:
            assert_accrual_reversible(accrual)
        self.assertIn('CPV-b1', str(caught.exception))
        with self.assertRaises(ValidationError):
            reverse_payroll_voucher(company=self.company, source_type='PAYROLL_ACCRUAL',
                                    hrm_object_id=self.RUN)

        # Once the disbursement is off the books, the accrual may follow.
        disbursement.status = 'ARCHIVED'
        disbursement.save(update_fields=['status'])
        _, original, outcome = reverse_payroll_voucher(
            company=self.company, source_type='PAYROLL_ACCRUAL', hrm_object_id=self.RUN)
        self.assertEqual((original.pk, outcome), (accrual.pk, 'CANCELLED'))

    def test_the_guard_ignores_other_runs_and_non_accruals(self):
        accrual = self._accrue()
        other = self._disbursement(accrual)
        other.external_id = 'PAYROLL_DISB:9010:b1'
        other.save(update_fields=['external_id'])
        assert_accrual_reversible(accrual)
        assert_accrual_reversible(other)

    # ------------------------------------------------------------- run-vouchers

    def test_parse_payroll_key(self):
        self.assertEqual(_parse_payroll_key('PAYROLL_DISB:300:ab12'), ('PAYROLL_DISB', '300', 'ab12', False))
        self.assertEqual(_parse_payroll_key('PAYROLL_ACCRUAL:300:REVERSED:x-y'),
                         ('PAYROLL_ACCRUAL', '300', '', True))
        self.assertEqual(_parse_payroll_key('PAYROLL_CC_RECLASS:298:48063:2:CANCELLED:z'),
                         ('PAYROLL_CC_RECLASS', '298', '48063:2', True))

    def test_run_vouchers_lists_the_run_and_nothing_else(self):
        accrual = self._accrue()
        self._disbursement(accrual, 'b1')
        stranger = self._disbursement(accrual, 'b2')
        stranger.external_id = 'PAYROLL_DISB:9010:b2'
        stranger.save(update_fields=['external_id'])
        request = factory.get('/', {'company_reference_id': self.company.reference_id,
                                    'hrm_object_id': self.RUN})
        response = _open(HRMPayrollRunVouchersView)(request)
        self.assertEqual(response.status_code, 200, response.data)
        rows = {(v['source_type'], v['batch_seq']) for v in response.data['vouchers']}
        self.assertEqual(rows, {('PAYROLL_ACCRUAL', ''), ('PAYROLL_DISB', 'b1')})
        accrual_row = next(v for v in response.data['vouchers'] if v['source_type'] == 'PAYROLL_ACCRUAL')
        self.assertEqual(accrual_row['amount'], '60000.00')

    # ------------------------------------------------------------- coverage

    def test_coverage_includes_leavers_and_unknown_employees(self):
        self.emp2.employee_status = 'Resigned'
        self.emp2.save(update_fields=['employee_status'])
        rows = [{'employee_id': 'A1', 'payroll_location_id': self.location_a.reference_id},
                {'employee_id': 'A2', 'payroll_location_id': '999999'},
                {'employee_id': 'NOPE', 'payroll_location_id': self.location_a.reference_id}]
        request = factory.post('/', {'company_reference_id': self.company.reference_id,
                                     'employees': rows}, format='json')
        response = _open(HRMPayrollCostCenterCoverageView)(request)
        self.assertEqual(response.status_code, 200, response.data)
        listed = {row['employee_id']: row['reason'] for row in response.data['unassigned_employees']}
        # The leaver is checked at the location frozen on the record, which has no cost centre.
        self.assertIn('A2', listed)
        self.assertEqual(listed['NOPE'], 'EMPLOYEE_NOT_SYNCED')
        self.assertNotIn('A1', listed)
        self.assertEqual(response.data['checked'], 3)


class InstancePairingTests(TestCase):

    def test_pairs_with_the_first_hrm_and_refuses_another(self):
        instance_pairing.check_peer('hrm-1')
        self.assertEqual(IntegrationIdentity.current().paired_peer_id, 'hrm-1')
        with self.assertRaises(instance_pairing.InstanceMismatch):
            instance_pairing.check_peer('hrm-2')

    def test_the_view_answers_409_to_an_unpaired_hrm_and_stamps_its_own_id(self):
        instance_pairing.check_peer('hrm-1')
        view = _open(HRMPayrollRunVouchersView)
        refused = view(factory.get('/', {'company_reference_id': 'x', 'hrm_object_id': '1'},
                                   HTTP_X_NEXORA_INSTANCE='hrm-2'))
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(str(refused.data['code']), instance_pairing.CODE)
        allowed = view(factory.get('/', {'company_reference_id': 'x', 'hrm_object_id': '1'},
                                   HTTP_X_NEXORA_INSTANCE='hrm-1'))
        self.assertNotEqual(allowed.status_code, 409)
        self.assertEqual(allowed[instance_pairing.HEADER],
                         str(IntegrationIdentity.current().instance_id))
