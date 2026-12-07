"""A new HRM workflow's first submission registers its task type, even though it fails."""

from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory

from hrm_bridge.models import HRMTaskSnapshot, HRMTaskType
from snapshot.models import CompanyModelSnapShot
from sync_consumer.hrm_signatory_views import HRMSignatoryCreateApprovalsView


class TaskTypeRegistrationTest(TransactionTestCase):
    # Real transactions: the point is what survives the handler's rollback.

    def submit(self, **view_options):
        request = APIRequestFactory().post('/', {
            'task_type': 'brand_new_workflow', 'hrm_object_id': '1', 'company_id': 'TT01',
        }, format='json')
        return HRMSignatoryCreateApprovalsView.as_view(**view_options)(request)

    def test_the_type_survives_a_submission_with_no_engine(self):
        CompanyModelSnapShot.objects.create(
            reference_id='TT01', reference_source='hrm', company_name='Co', company_short_name='C',
        )
        for _ in range(2):
            response = self.submit(authentication_classes=[], permission_classes=[])
            self.assertEqual(response.status_code, 400)
            self.assertIn('No active signatory engine', response.data['error'])
        self.assertEqual(HRMTaskType.objects.get(key='brand_new_workflow').label, 'Brand New Workflow')
        self.assertFalse(HRMTaskSnapshot.objects.exists())

    def test_an_unverified_caller_registers_nothing(self):
        self.assertIn(self.submit().status_code, (401, 403))
        self.assertFalse(HRMTaskType.objects.filter(key='brand_new_workflow').exists())
