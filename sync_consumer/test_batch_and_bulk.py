"""
Batched HRM -> ERP traffic: the batch webhook, batch application, and the bulk
signatory read that replaced per-row calls.
"""
import hashlib
import hmac
import json
import time
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from audit.models import SyncAuditLog
from snapshot.models import CompanyModelSnapShot

from .services import SyncService
from .tasks import process_webhook_batch
from .webhook_service import WebhookService

SECRET = 'test-secret'


def _signed_post(client, path, payload, service='hrm'):
    body = json.dumps(payload)
    timestamp = str(int(time.time()))
    signature = hmac.new(
        SECRET.encode(), f"{service}:{timestamp}:{body}".encode(), hashlib.sha256,
    ).hexdigest()
    return client.post(
        path, data=body, content_type='application/json',
        HTTP_X_SERVICE_NAME=service, HTTP_X_SERVICE_SIGNATURE=signature, HTTP_X_TIMESTAMP=timestamp,
    )


def _company_event(reference_id, name, action='created'):
    return {'entity_type': 'company', 'action': action,
            'data': {'id': reference_id, 'name': name, 'status': 'ACTIVE'}}


@override_settings(SERVICE_AUTH_SECRET=SECRET, ALLOWED_SERVICES=['hrm'])
class WebhookBatchReceiverTests(TestCase):
    URL = '/api/sync_consumer/webhook/batch/'

    def setUp(self):
        self.client = APIClient()

    @mock.patch('sync_consumer.views.process_webhook_batch')
    def test_a_batch_is_queued_as_one_task_and_unknown_types_are_ignored(self, task):
        events = [
            {'entity_type': 'attendance', 'action': 'updated', 'data': {'id': n}} for n in range(3)
        ] + [{'entity_type': 'holiday', 'action': 'created', 'data': {'id': 1}}]

        response = _signed_post(self.client, self.URL, {'schema_version': 1, 'events': events})

        self.assertEqual(response.status_code, 202)
        task.delay.assert_called_once()
        self.assertEqual(len(task.delay.call_args[0][0]), 3)
        self.assertEqual(response.json()['ignored'], 1)

    @mock.patch('sync_consumer.views.process_webhook_batch')
    def test_an_incomplete_event_rejects_the_batch(self, task):
        events = [_company_event(1, 'Acme'), {'entity_type': 'company', 'action': 'created'}]

        response = _signed_post(self.client, self.URL, {'events': events})

        self.assertEqual(response.status_code, 400)
        task.delay.assert_not_called()

    @mock.patch('sync_consumer.views.process_webhook_batch')
    def test_a_broker_outage_asks_hrm_to_retry(self, task):
        task.delay.side_effect = ConnectionError('broker down')

        response = _signed_post(self.client, self.URL, {'events': [_company_event(1, 'Acme')]})

        self.assertEqual(response.status_code, 503)

    def test_an_unsigned_batch_is_refused(self):
        response = self.client.post(self.URL, data={'events': []}, format='json')
        self.assertIn(response.status_code, (401, 403))


class WebhookBatchProcessingTests(TestCase):

    def test_events_apply_in_order_with_one_audit_row_per_entity_type(self):
        failed = WebhookService().process_batch([
            _company_event(70, 'Acme'),
            _company_event(70, 'Acme Ltd', action='updated'),
        ])

        self.assertEqual(failed, [])
        snapshot = CompanyModelSnapShot.objects.get(reference_id='70', reference_source='hrm')
        self.assertEqual(snapshot.company_name, 'Acme Ltd')
        log = SyncAuditLog.objects.get(sync_type='push', entity_type='company')
        self.assertEqual(log.records_processed, 2)
        self.assertEqual(log.records_created, 1)
        self.assertEqual(log.sync_status, 'success')

    def test_a_failing_event_is_returned_without_stopping_the_batch(self):
        with mock.patch.object(SyncService, 'upsert_company', side_effect=[RuntimeError('boom'), 'created']):
            failed = WebhookService().process_batch([_company_event(71, 'Bad'), _company_event(72, 'Good')])

        self.assertEqual([event['data']['id'] for event in failed], [71])
        log = SyncAuditLog.objects.get(sync_type='push', entity_type='company')
        self.assertEqual(log.sync_status, 'partial')
        self.assertEqual(log.records_failed, 1)

    def test_the_task_retries_failed_events_individually(self):
        bad = _company_event(73, 'Bad')
        with mock.patch.object(WebhookService, 'process_batch', return_value=[bad]), \
                mock.patch('sync_consumer.tasks.process_webhook_event') as single:
            result = process_webhook_batch([bad, _company_event(74, 'Good')])

        single.delay.assert_called_once_with(bad)
        self.assertEqual(result, {'processed': 2, 'failed': 1})


@override_settings(SERVICE_AUTH_SECRET=SECRET, ALLOWED_SERVICES=['hrm'])
class SignatoryBulkReadTests(TestCase):
    URL = '/api/sync_consumer/hrm-signatory/bulk/'

    def setUp(self):
        self.client = APIClient()

    def test_unknown_records_fail_individually(self):
        response = _signed_post(self.client, self.URL, {
            'task_type': 'employee_loan', 'hrm_object_ids': [1, '2', 1],
        })

        self.assertEqual(response.status_code, 200)
        results = response.json()['results']
        self.assertEqual(set(results), {'1', '2'})
        for parts in results.values():
            self.assertEqual(set(parts), {'details', 'history'})
            self.assertIs(parts['details']['success'], False)

    def test_ids_are_required(self):
        response = _signed_post(self.client, self.URL, {'task_type': 'employee_loan', 'hrm_object_ids': []})
        self.assertEqual(response.status_code, 400)

    def test_include_is_limited_to_known_parts(self):
        response = _signed_post(self.client, self.URL, {
            'task_type': 'employee_loan', 'hrm_object_ids': [1], 'include': ['everything'],
        })
        self.assertEqual(response.status_code, 400)
