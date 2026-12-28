"""
A chain left under an HRM id by an earlier record must not block, or leak into, a new one.

ERP knows an HRM record only by (task_type, hrm_object_id). With ``replace_stale`` HRM says
the record being submitted is a locked draft, so any chain found is archived and a new one
is built from the current engine.
"""
from unittest import mock

from rest_framework.test import APIRequestFactory

from hrm_bridge.models import HRMTaskSnapshot
from sync_consumer.hrm_signatory_views import (
    HRMSignatoryCreateApprovalsView,
    HRMSignatoryEmployeeTasksView,
)
from system_manager.signatory_layer.models import ERPSignatoryApproval

from .test_inactive_approver_and_rollback import InactiveApproverBase


class ReplaceStaleChainTests(InactiveApproverBase):

    def setUp(self):
        super().setUp()
        self._create_chain()
        # The engine has moved on since the old chain was built.
        self.third = self._employee('IA-E3', 'Third Approver')
        self.engine.layers.get(layer_number=2).signatories.set([self.third])

    def submit(self, **extra):
        request = APIRequestFactory().post('/', {
            'task_type': 'payroll_run', 'hrm_object_id': 301, 'company_id': 'IA01',
            'payload': {'new': True}, **extra,
        }, format='json')
        view = HRMSignatoryCreateApprovalsView.as_view(authentication_classes=[], permission_classes=[])
        with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            return view(request)

    def tasks_of(self, employee):
        request = APIRequestFactory().get('/', {
            'task_type': 'payroll_run', 'employee_id': employee.employee_id,
        })
        view = HRMSignatoryEmployeeTasksView.as_view(authentication_classes=[], permission_classes=[])
        return view(request).data['hrm_object_ids']

    def test_without_the_flag_an_existing_chain_is_refused(self):
        response = self.submit()

        self.assertEqual(response.status_code, 400)
        self.assertIn('Approvals already exist', response.data['error'])

    def test_the_old_chain_is_archived_and_the_new_one_uses_todays_engine(self):
        response = self.submit(replace_stale=True)

        self.assertEqual(response.status_code, 201, response.data)
        new = HRMTaskSnapshot.objects.get(task_type=self.task_type, hrm_object_id='301')
        self.assertNotEqual(new.pk, self.snapshot.pk)
        self.assertEqual(
            list(ERPSignatoryApproval.objects.filter(task_object_id=str(new.pk))
                 .order_by('sequence').values_list('role_approvers__employee_id', flat=True)),
            ['IA-E1', 'IA-E3'],
        )

        self.snapshot.refresh_from_db()
        self.assertTrue(self.snapshot.hrm_object_id.startswith('stale-'))
        self.assertEqual(self.snapshot.status, 'cancelled')
        self.assertEqual(self.snapshot.payload['archived_hrm_object_id'], '301')
        old_rows = ERPSignatoryApproval.all_objects.filter(task_object_id=str(self.snapshot.pk))
        self.assertEqual(old_rows.count(), 2)
        self.assertFalse(old_rows.filter(is_current_round=True).exists())

    def test_archived_ids_never_reach_hrm(self):
        self.submit(replace_stale=True)

        self.assertEqual(self.tasks_of(self.first), ['301'])
        self.assertEqual(self.tasks_of(self.second), [])

    def test_a_failed_submission_leaves_the_old_chain_in_place(self):
        self._resign(self.third)

        response = self.submit(replace_stale=True)

        self.assertEqual(response.status_code, 400)
        self.snapshot.refresh_from_db()
        self.assertEqual(self.snapshot.hrm_object_id, '301')
        self.assertEqual(ERPSignatoryApproval.objects.filter(task_object_id=str(self.snapshot.pk)).count(), 2)

    def test_the_flag_changes_nothing_when_there_is_no_chain(self):
        ERPSignatoryApproval.all_objects.all().delete()

        self.assertEqual(self.submit(replace_stale=True).status_code, 201)
        self.assertEqual(HRMTaskSnapshot.objects.count(), 1)
