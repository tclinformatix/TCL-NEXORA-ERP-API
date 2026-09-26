"""
Tests for the HRM -> ERP sync consumer.

Covered:
- WebhookService routing for master entities (create/update/soft-delete)
- WebhookService rejects unknown entity types
- ServiceAuthentication (valid / bad signature / expired / unknown service)
- SyncService incremental pull: pagination loop + high-water-mark advance
- The `_ref` / date-parse helpers (the old ``"None"`` string bug)
"""

import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from audit.models import SyncAuditLog
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from .authentication import ServiceAuthentication
from .models import SyncState
from .services import SyncService, _ref, _parse_date
from .webhook_service import WebhookService


class HelperTests(TestCase):
    def test_ref_coerces_missing_to_none(self):
        self.assertIsNone(_ref(None))
        self.assertIsNone(_ref(''))
        self.assertEqual(_ref(123), '123')

    def test_parse_date_bad_input_returns_none(self):
        self.assertIsNone(_parse_date(None))
        self.assertIsNone(_parse_date('not-a-date'))
        self.assertEqual(str(_parse_date('2026-01-15')), '2026-01-15')


class WebhookServiceTests(TestCase):
    def test_company_created_upserts_snapshot_and_audit(self):
        WebhookService().process('company', 'created', {'id': 7, 'name': 'Acme', 'status': 'ACTIVE'})

        snap = CompanyModelSnapShot.objects.get(reference_id='7', reference_source='hrm')
        self.assertEqual(snap.company_name, 'Acme')
        self.assertEqual(snap.health, 'active')

        log = SyncAuditLog.objects.filter(sync_type='push', entity_type='company').latest('started_at')
        self.assertEqual(log.sync_status, 'success')
        self.assertEqual(log.records_created, 1)

    def test_employee_deleted_soft_deletes(self):
        EmployeeModelSnapshot.objects.create(
            employee_id='EMP1', employee_full_name='Jo', employee_status='Active', health='active')
        WebhookService().process('employee', 'deleted', {'employee_id': 'EMP1'})

        snap = EmployeeModelSnapshot.objects.get(employee_id='EMP1')
        self.assertEqual(snap.health, 'inactive')
        self.assertEqual(snap.employee_status, 'Terminated')

    def test_employee_missing_department_is_null_not_string_none(self):
        WebhookService().process('employee', 'created', {
            'employee_id': 'EMP2', 'employee_full_name': 'No Dept', 'employee_status': 'Active'})
        snap = EmployeeModelSnapshot.objects.get(employee_id='EMP2')
        self.assertIsNone(snap.employee_department_id)  # not the literal "None"

    def test_unknown_entity_type_raises(self):
        with self.assertRaises(ValueError):
            WebhookService().process('bogus', 'created', {'id': 1})


@override_settings(SERVICE_AUTH_SECRET='test-secret', ALLOWED_SERVICES=['hrm'])
class ServiceAuthenticationTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.auth = ServiceAuthentication()

    def _request(self, body_bytes, service='hrm', ts=None, secret='test-secret', sig=None):
        ts = ts or str(int(time.time()))
        if sig is None:
            message = f"{service}:{ts}:{body_bytes.decode('utf-8')}"
            sig = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
        return self.factory.post(
            '/api/sync_consumer/webhook/', data=body_bytes, content_type='application/json',
            HTTP_X_SERVICE_NAME=service, HTTP_X_SERVICE_SIGNATURE=sig, HTTP_X_TIMESTAMP=ts)

    def test_valid_signature_passes(self):
        body = json.dumps({'entity_type': 'company'}).encode()
        # request.auth marks a verified service call; there is no user object.
        self.assertEqual(self.auth.authenticate(self._request(body)), (None, 'service'))

    def test_bad_signature_rejected(self):
        body = json.dumps({'x': 1}).encode()
        with self.assertRaises(AuthenticationFailed):
            self.auth.authenticate(self._request(body, sig='deadbeef'))

    def test_expired_timestamp_rejected(self):
        body = json.dumps({'x': 1}).encode()
        old = str(int(time.time()) - 600)
        with self.assertRaises(AuthenticationFailed):
            self.auth.authenticate(self._request(body, ts=old))

    def test_unknown_service_rejected(self):
        body = json.dumps({'x': 1}).encode()
        with self.assertRaises(AuthenticationFailed):
            self.auth.authenticate(self._request(body, service='intruder'))


class IncrementalPullTests(TestCase):
    def _response(self, data, has_more):
        resp = MagicMock()
        resp.json.return_value = {'data': data, 'has_more': has_more}
        return resp

    def test_pagination_loops_and_advances_high_water_mark(self):
        svc = SyncService()
        svc.client = MagicMock()
        # Two pages of companies, then stop.
        svc.client.get.side_effect = [
            self._response([{'id': 1, 'name': 'A', 'status': 'ACTIVE'}], has_more=True),
            self._response([{'id': 2, 'name': 'B', 'status': 'ACTIVE'}], has_more=False),
        ]

        stats = svc.sync_companies(triggered_by='test')

        self.assertEqual(stats['processed'], 2)
        self.assertEqual(stats['created'], 2)
        self.assertEqual(svc.client.get.call_count, 2)
        # High-water mark recorded on full success.
        self.assertTrue(SyncState.objects.filter(entity='company').exists())

    def test_incremental_passes_updated_since_after_first_run(self):
        svc = SyncService()
        svc.client = MagicMock()
        svc.client.get.return_value = self._response([], has_more=False)

        # Seed a prior high-water mark.
        SyncState.objects.create(entity='company', last_synced_at=timezone.now())

        svc.sync_companies(triggered_by='test')

        params = svc.client.get.call_args.kwargs['params']
        self.assertIn('updated_since', params)
