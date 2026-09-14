"""
Per-request authentication cost.

Every ERP request is authenticated against HRM. These pin the three things that
keep that cheap: the middleware and DRF share one validation, repeats of a token
are served from the process-local cache, and no cache outlives the token.
"""
import base64
import json
import time
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.request import Request

from authentication import client as auth_client
from authentication.client import HRMAuthClient
from authentication.drf_auth import HRMJWTAuthentication
from authentication.middleware import HRMAuthenticationMiddleware

USER_DATA = {'valid': True, 'user_id': 7, 'username': 'TCL10001', 'employee_id': 'TCL10001'}


def _segment(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b'=').decode()


def _jwt(expires_in):
    return f"{_segment({'alg': 'HS256'})}.{_segment({'exp': int(time.time()) + expires_in})}.signature"


def _hrm_accepts():
    response = mock.Mock(status_code=200)
    response.json.return_value = dict(USER_DATA)
    return response


@override_settings(HRM_AUTH_URL='http://hrm.test/api/auth/service/validate-token/', AUTH_CACHE_TTL=300)
class RequestAuthenticationTests(TestCase):

    def setUp(self):
        cache.clear()
        auth_client._local_auth_cache.clear()

    def test_middleware_and_drf_share_one_validation(self):
        token = _jwt(3600)
        request = RequestFactory().get('/api/anything/', HTTP_AUTHORIZATION=f'Bearer {token}')

        with mock.patch.object(HRMAuthClient, 'validate_token', return_value=dict(USER_DATA)) as validate:
            HRMAuthenticationMiddleware(lambda r: None).process_request(request)
            user, auth = HRMJWTAuthentication().authenticate(Request(request))

        self.assertEqual(validate.call_count, 1)
        self.assertIs(user, request.user)
        self.assertEqual(auth, token)

    def test_drf_still_validates_when_the_middleware_did_not(self):
        token = _jwt(3600)
        request = RequestFactory().get('/api/anything/', HTTP_AUTHORIZATION=f'Bearer {token}')

        with mock.patch.object(HRMAuthClient, 'validate_token', return_value=dict(USER_DATA)) as validate:
            user, _ = HRMJWTAuthentication().authenticate(Request(request))

        self.assertEqual(validate.call_count, 1)
        self.assertEqual(user.username, 'TCL10001')

    def test_a_repeated_token_is_served_without_hrm_or_redis(self):
        token = _jwt(3600)
        with mock.patch('authentication.client.get_session') as session:
            session.return_value.post.return_value = _hrm_accepts()
            HRMAuthClient.validate_token(token)
            cache.clear()  # the shared cache is gone; the local layer still answers
            result = HRMAuthClient.validate_token(token)

        self.assertEqual(session.return_value.post.call_count, 1)
        self.assertEqual(result['username'], 'TCL10001')

    def test_a_cached_validation_never_outlives_the_token(self):
        ttl = HRMAuthClient._cache_ttl_for(_jwt(20), 300)
        self.assertLessEqual(ttl, 20)
        self.assertGreater(ttl, 10)
        self.assertEqual(HRMAuthClient._cache_ttl_for('not-a-jwt', 300), 300)

    def test_an_expired_token_is_not_cached(self):
        token = _jwt(-5)
        with mock.patch('authentication.client.get_session') as session:
            session.return_value.post.return_value = _hrm_accepts()
            HRMAuthClient.validate_token(token)

        self.assertIsNone(cache.get(HRMAuthClient._get_cache_key(token)))
        self.assertIsNone(auth_client._local_auth_cache.get(HRMAuthClient._get_cache_key(token)))
