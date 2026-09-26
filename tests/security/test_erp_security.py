"""
ERP side of the auth hardening: service signatures, the login (sid) caches,
blocked users, company-scoped lookups, report tokens and gated endpoints.
"""
import json
import time
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import Resolver404, resolve
from rest_framework.test import APIClient

from accounting.bank_management.models import Bank
from authentication.client import AuthenticationError, HRMAuthClient
from authentication.report_token_utils import create_report_token, resolve_report_token
from authentication.service_signing import ServiceSignatureError, sign_headers, verify_request
from authentication.session_context import (
    current_sid, is_sid_revoked, reset_current_sid, revoke_sid, set_current_sid,
)
from permission_manager.client import HRMPermissionClient, _local_version_cache
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.company_scope import company_accessible, company_path, scoped_get

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'erp-security'}}
SERVICE = 'hrm'
SECRET = 'erp-security-secret'


def _meta(headers):
    return {f"HTTP_{key.upper().replace('-', '_')}": value for key, value in headers.items()}


def user_data(**overrides):
    data = {
        'valid': True, 'user_id': 'u-1', 'username': 'TCL1', 'employee_id': 'TCL1',
        'is_blocked': False, 'is_active': True, 'is_superuser': False, 'is_staff': False,
        'sid': 'sid-1', 'company_reference_id': 1,
    }
    data.update(overrides)
    return data


@override_settings(CACHES=LOCMEM, ALLOWED_SERVICES=[SERVICE], SERVICE_AUTH_SECRET=SECRET)
class ServiceSignatureTests(SimpleTestCase):

    def setUp(self):
        cache.clear()

    def _post(self, headers, body='{}'):
        return RequestFactory().post('/api/x/', data=body, content_type='application/json', **_meta(headers))

    def test_signed_request_is_accepted_once(self):
        headers = sign_headers(SERVICE, SECRET, '{}')
        self.assertEqual(verify_request(self._post(headers)), SERVICE)
        with self.assertRaises(ServiceSignatureError):
            verify_request(self._post(headers))

    def test_missing_headers_are_refused(self):
        with self.assertRaises(ServiceSignatureError):
            verify_request(self._post({}))

    @override_settings(SERVICE_AUTH_ACCEPT_LEGACY=False)
    def test_tampered_body_is_refused(self):
        headers = sign_headers(SERVICE, SECRET, '{"a": 1}')
        with self.assertRaises(ServiceSignatureError):
            verify_request(self._post(headers, '{"a": 2}'))


@override_settings(CACHES=LOCMEM, ALLOWED_SERVICES=[SERVICE], SERVICE_AUTH_SECRET=SECRET)
class ServiceEndpointTests(TestCase):

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_the_unauthenticated_auth_webhook_is_gone(self):
        with self.assertRaises(Resolver404):
            resolve('/api/auth/webhook/')

    def test_sync_webhook_refuses_unsigned_calls(self):
        response = self.client.post('/api/sync_consumer/webhook/', {'entity_type': 'company'}, format='json')
        self.assertIn(response.status_code, (401, 403))

    def test_session_revoked_needs_a_signature(self):
        response = self.client.post('/api/auth/session-revoked/', {'sid': 'abc'}, format='json')
        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(is_sid_revoked('abc'))

    def test_session_revoked_marks_the_login(self):
        body = json.dumps({'sid': 'abc'})
        response = self.client.post('/api/auth/session-revoked/', data=body, content_type='application/json',
                                    **_meta(sign_headers(SERVICE, SECRET, body)))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(is_sid_revoked('abc'))


@override_settings(CACHES=LOCMEM, HRM_AUTH_URL='http://hrm.test/api/auth/service/validate-token/',
                   SERVICE_AUTH_SECRET=SECRET, SERVICE_NAME='erp_service')
class TokenValidationTests(TestCase):

    def setUp(self):
        cache.clear()
        from authentication.client import _local_auth_cache
        _local_auth_cache.clear()

    def _hrm_answers(self, data, status=200):
        response = mock.Mock(status_code=status)
        response.json.return_value = data
        return mock.patch('authentication.client.get_session', return_value=mock.Mock(post=mock.Mock(return_value=response)))

    def test_a_blocked_user_is_refused_even_if_hrm_says_valid(self):
        with self._hrm_answers(user_data(is_blocked=True)):
            with self.assertRaises(AuthenticationError):
                HRMAuthClient.validate_token('tok-blocked')

    def test_a_revoked_login_is_refused_from_the_shared_cache(self):
        with self._hrm_answers(user_data(sid='sid-9')):
            HRMAuthClient.validate_token('tok-9')
        from authentication.client import _local_auth_cache
        _local_auth_cache.clear()  # other workers only share Redis
        revoke_sid('sid-9')
        with self.assertRaises(AuthenticationError):
            HRMAuthClient.validate_token('tok-9')

    @override_settings(AUTH_CACHE_TTL=3600, AUTH_CACHE_MAX_TTL=60)
    def test_validations_are_cached_briefly(self):
        with self._hrm_answers(user_data()), mock.patch('authentication.client.cache.set') as cache_set:
            HRMAuthClient.validate_token('tok-ttl')
        ttl = cache_set.call_args[0][2]
        self.assertLessEqual(ttl, 60)


@override_settings(CACHES=LOCMEM)
class LoginScopedPermissionCacheTests(TestCase):

    def setUp(self):
        cache.clear()
        _local_version_cache.clear()
        cache.set('erp_perm_version', 3, None)

    def test_each_login_gets_its_own_cache_keys(self):
        token = set_current_sid('login-a')
        try:
            key_a = HRMPermissionClient._get_cache_key('erp_perm_check', 'TCL1', 'f', 'view', '')
        finally:
            reset_current_sid(token)
        token = set_current_sid('login-b')
        try:
            key_b = HRMPermissionClient._get_cache_key('erp_perm_check', 'TCL1', 'f', 'view', '')
        finally:
            reset_current_sid(token)
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(current_sid(), '')

    def test_a_new_login_does_not_see_the_old_logins_answer(self):
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               return_value={'has_permission': True}) as hrm:
            token = set_current_sid('old')
            HRMPermissionClient.check_user_permission('TCL1', 'f', 'view')
            reset_current_sid(token)

            hrm.return_value = {'has_permission': False}
            token = set_current_sid('new')
            self.assertFalse(HRMPermissionClient.check_user_permission('TCL1', 'f', 'view'))
            reset_current_sid(token)
        self.assertEqual(hrm.call_count, 2)

    def test_clear_user_permission_cache_uses_the_cached_identity(self):
        from permission_manager.utils import clear_user_permission_cache
        user = mock.Mock(id='u-1', username='TCL1', employee_id='EMP-9')
        with mock.patch.object(HRMPermissionClient, 'clear_user_cache') as clear:
            clear_user_permission_cache(user)
        clear.assert_called_once_with('TCL1')


class CompanyScopeTests(TestCase):

    def setUp(self):
        self.mine = CompanyModelSnapShot.objects.create(reference_id='1', company_name='Mine')
        self.theirs = CompanyModelSnapShot.objects.create(reference_id='2', company_name='Theirs')
        employee = EmployeeModelSnapshot.objects.create(
            employee_id='SECU1', company_reference_id='1', employee_full_name='Sec', employee_status='active')
        self.my_bank = Bank.objects.create(company=self.mine, name='My Bank', short_name='MB', created_by=employee)
        self.their_bank = Bank.objects.create(company=self.theirs, name='Their Bank', short_name='TB',
                                              created_by=employee)
        patcher = mock.patch('system_manager.utils.company_scope.user_companies', return_value=[self.mine])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.request = RequestFactory().get('/')

    def test_paths_are_found(self):
        from accounting.cheque_management.models import ChequeBook
        self.assertEqual(company_path(Bank), 'company')
        self.assertEqual(company_path(ChequeBook), 'bank_account__company')
        self.assertEqual(company_path(CompanyModelSnapShot), 'pk')

    def test_another_companys_record_does_not_exist(self):
        self.assertEqual(scoped_get(self.request, Bank, pk=self.my_bank.pk), self.my_bank)
        with self.assertRaises(Bank.DoesNotExist):
            scoped_get(self.request, Bank, pk=self.their_bank.pk)

    def test_company_access(self):
        self.assertTrue(company_accessible(self.request, self.mine.pk))
        self.assertFalse(company_accessible(self.request, self.theirs.pk))
        self.assertFalse(company_accessible(self.request, None))


@override_settings(CACHES=LOCMEM)
class CompanyScopedEndpointTests(TestCase):
    """The bank endpoints, end to end through the auth middleware."""

    def setUp(self):
        cache.clear()
        self.mine = CompanyModelSnapShot.objects.create(reference_id='1', company_name='Mine')
        self.theirs = CompanyModelSnapShot.objects.create(reference_id='2', company_name='Theirs')
        employee = EmployeeModelSnapshot.objects.create(
            employee_id='SECU2', company_reference_id='1', employee_full_name='Sec', employee_status='active')
        self.their_bank = Bank.objects.create(company=self.theirs, name='Their Bank', short_name='TB',
                                              created_by=employee)
        self.my_bank = Bank.objects.create(company=self.mine, name='My Bank', short_name='MB', created_by=employee)
        for target, value in (
            ('authentication.client.HRMAuthClient.validate_token', user_data()),
            ('permission_manager.client.HRMPermissionClient.check_user_permission', True),
            ('system_manager.utils.company_scope.user_companies', [self.mine]),
        ):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer test-token')

    def test_reading_another_companys_bank_is_a_404(self):
        self.assertEqual(self.client.get(f'/api/accounting/bank/{self.my_bank.pk}/get/').status_code, 200)
        self.assertEqual(self.client.get(f'/api/accounting/bank/{self.their_bank.pk}/get/').status_code, 404)

    def test_updating_another_companys_bank_is_refused(self):
        response = self.client.patch(f'/api/accounting/bank/{self.their_bank.pk}/update/', {'name': 'Pwned'},
                                     format='json')
        self.assertNotEqual(response.status_code, 200)
        self.their_bank.refresh_from_db()
        self.assertEqual(self.their_bank.name, 'Their Bank')

    def test_moving_a_bank_to_another_company_is_refused(self):
        response = self.client.patch(f'/api/accounting/bank/{self.my_bank.pk}/update/',
                                     {'company': str(self.theirs.pk)}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_listing_another_companys_banks_is_refused(self):
        response = self.client.get('/api/accounting/bank/fetch/', {'company_id': str(self.theirs.pk)})
        self.assertEqual(response.status_code, 403)


@override_settings(CACHES=LOCMEM)
class CreateTaskApprovalsScopeTests(TestCase):
    """create-task-approvals is open to every user, but only for their own companies' records."""

    URL = '/api/system-manager/signatory-layer-approval/create-task-approvals/'

    def setUp(self):
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryEngine

        cache.clear()
        self.mine = CompanyModelSnapShot.objects.create(reference_id='1', company_name='Mine')
        self.theirs = CompanyModelSnapShot.objects.create(reference_id='2', company_name='Theirs')
        task_type = ContentType.objects.get_for_model(CompanyModelSnapShot)
        self.my_engine = ERPSignatoryEngine.objects.create(company=self.mine, task_content_type=task_type)
        self.their_engine = ERPSignatoryEngine.objects.create(company=self.theirs, task_content_type=task_type)
        for target, value in (
            ('authentication.client.HRMAuthClient.validate_token', user_data()),
            ('system_manager.utils.company_scope.user_companies', [self.mine]),
            ('system_manager.signatory_layer.erp_signatory_approval.utils.'
             'ERPSignatoryApprovalUtils.create_approvals_for_task', []),
        ):
            patcher = mock.patch(target, return_value=value)
            self.addCleanup(patcher.stop)
            if target.endswith('create_approvals_for_task'):
                self.create = patcher.start()
            else:
                patcher.start()
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer test-token')

    def _post(self, engine, task):
        return self.client.post(self.URL, {
            'signatory_engine_id': engine.pk, 'task_object_id': task.pk,
            'model_name': CompanyModelSnapShot._meta.model_name,
        }, format='json')

    def test_own_engine_and_record_are_accepted(self):
        self.assertEqual(self._post(self.my_engine, self.mine).status_code, 201)
        self.create.assert_called_once()

    def test_another_companys_engine_is_not_found(self):
        response = self._post(self.their_engine, self.mine)
        self.assertEqual(response.status_code, 400)
        self.assertIn('not found', response.json()['error'])
        self.create.assert_not_called()

    def test_another_companys_record_is_not_found(self):
        response = self._post(self.my_engine, self.theirs)
        self.assertEqual(response.status_code, 400)
        self.assertIn('not found', response.json()['error'])
        self.create.assert_not_called()

    def test_a_malformed_id_is_a_400(self):
        response = self.client.post(self.URL, {
            'signatory_engine_id': 'abc', 'task_object_id': 'x',
            'model_name': CompanyModelSnapShot._meta.model_name,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.create.assert_not_called()


@override_settings(CACHES=LOCMEM)
class ReportTokenTests(TestCase):

    def setUp(self):
        cache.clear()

    def _request(self, method, path):
        return getattr(RequestFactory(), method)(path)

    def test_scoped_to_get_under_the_report_path(self):
        token = create_report_token('jwt-1')
        self.assertEqual(resolve_report_token(token, self._request('get', '/api/accounting/report/movement/x/')), 'jwt-1')
        self.assertIsNone(resolve_report_token(token, self._request('post', '/api/accounting/report/movement/x/')))
        self.assertIsNone(resolve_report_token(token, self._request('get', '/api/accounting/bank/')))

    def test_legacy_entries_get_the_default_scope(self):
        cache.set('report_token:legacy', 'jwt-2', 60)
        self.assertEqual(resolve_report_token('legacy', self._request('get', '/api/accounting/report/a/')), 'jwt-2')
        self.assertIsNone(resolve_report_token('legacy', self._request('get', '/api/procurement/x/')))


@override_settings(CACHES=LOCMEM)
class GatedEndpointTests(TestCase):

    def setUp(self):
        cache.clear()
        for target, value in (
            ('authentication.client.HRMAuthClient.validate_token', user_data()),
            ('permission_manager.client.HRMPermissionClient.check_user_permission', False),
        ):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer test-token')

    def test_asset_gl_posting_needs_the_asset_permission(self):
        response = self.client.post('/api/asset-management/asset/1/posting/post-acquisition/', {}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_gl_movement_needs_the_reports_permission(self):
        response = self.client.get('/api/accounting/movement/fetch-accounting-movement/')
        self.assertEqual(response.status_code, 403)

    def test_record_exports_need_the_page_permission(self):
        for url in (
            '/api/project-management/reports/boq-item-statement/pdf/?boq_item_id=1',
            '/api/project-management/reports/boq-budgeting-header/version-breakdown/pdf/?boq_budgeting_header_id=1',
            '/api/procurement/transaction-log/fetch/',
            '/api/procurement/transaction-log/1/procurement-chain/',
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)


class UploadGuardTests(SimpleTestCase):

    def test_blocked_file_types(self):
        from authentication.upload_guard import is_blocked_filename
        self.assertTrue(is_blocked_filename('invoice.html'))
        self.assertTrue(is_blocked_filename('logo.svg'))
        self.assertFalse(is_blocked_filename('invoice.pdf'))


class ProductionSettingsTests(SimpleTestCase):

    STRONG_KEY = 'k' * 64

    def _load_prod(self, secret_key):
        import importlib
        import os
        with mock.patch.dict(os.environ, {
            'SECRET_KEY': secret_key,
            'PROD_ALLOWED_HOSTS': 'erp-api.example.com',
            'PROD_CORS_ALLOWED_ORIGINS': 'https://erp.example.com',
        }):
            try:
                importlib.reload(importlib.import_module('nexora_erp.settings.base'))
                return importlib.reload(importlib.import_module('nexora_erp.settings.prod'))
            finally:
                self.addCleanup(importlib.reload, importlib.import_module('nexora_erp.settings.base'))

    def test_placeholder_and_short_keys_are_refused(self):
        from django.core.exceptions import ImproperlyConfigured
        for key in ('django-insecure-' + 'x' * 60, 'short-key'):
            with self.subTest(key=key[:16]), self.assertRaises(ImproperlyConfigured):
                self._load_prod(key)

    def test_production_is_locked_down(self):
        prod = self._load_prod(self.STRONG_KEY)
        self.assertFalse(prod.DEBUG)
        self.assertEqual(prod.ALLOWED_HOSTS, ['erp-api.example.com'])
        self.assertFalse(prod.CORS_ALLOW_ALL_ORIGINS)
        self.assertTrue(prod.SESSION_COOKIE_SECURE)
        self.assertTrue(prod.CSRF_COOKIE_SECURE)
        self.assertEqual(prod.REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES'], ('rest_framework.renderers.JSONRenderer',))
        self.assertEqual(prod.FILE_UPLOAD_HANDLERS[0], 'authentication.upload_guard.BlockedFileTypeUploadHandler')
