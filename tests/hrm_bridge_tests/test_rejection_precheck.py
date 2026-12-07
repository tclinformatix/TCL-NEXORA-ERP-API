"""HRM can veto a rejection; a vetoed one changes nothing, and silence is consent."""

from unittest import mock

from django.core.exceptions import ValidationError

from system_manager.signatory_layer.models import ERPSignatoryApproval

from .test_inactive_approver_and_rollback import InactiveApproverBase

POST = 'hrm_bridge.utils.HRMServiceClient.post'
REFUSED = {'allowed': False, 'reason': 'Already applied.'}


class RejectionPrecheckTest(InactiveApproverBase):

    def setUp(self):
        super().setUp()
        self._create_chain()
        self._rows().update(status='Approved')
        self.last = self._rows().get(sequence=2)
        self.last.status = 'Pending'
        self.last.save()

    def reject(self):
        self.last.reject(self.second, 'no')

    def override_reject(self):
        ERPSignatoryApproval.override_reject(self.snapshot, self.second, 'no')

    def status(self):
        return self._rows().get(sequence=2).status

    def test_a_veto_stops_both_kinds_of_rejection(self):
        for act in (self.reject, self.override_reject):
            with mock.patch(POST) as post:
                post.return_value.json.return_value = REFUSED
                with self.assertRaisesMessage(ValidationError, 'Already applied.'):
                    act()
            self.assertEqual(post.call_args.args[0], 'sync_provider/signatory-rejection-precheck/')
            self.assertEqual(self.status(), 'Pending')

    def test_it_goes_ahead_when_hrm_allows_or_cannot_be_reached(self):
        for answer in (mock.Mock(**{'json.return_value': {'allowed': True}}), None):
            for act in (self.reject, self.override_reject):
                self._rows().filter(sequence=2).update(status='Pending')
                self.last.refresh_from_db()
                with mock.patch(POST, return_value=answer):
                    act()
                self.assertEqual(self.status(), 'Rejected')
