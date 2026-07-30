"""
Regression tests for `require_any_permission`.

Written because that decorator denied *every* caller, superusers included, for as
long as it existed: `HRMPermissionClient.check_user_permission` declared
`company_id` with no default, the decorator omitted it, and the resulting
`TypeError` was swallowed by a bare `except ... : continue`. It gated `commit` and
`cancel` on all seven inventory bulk viewsets, so files could be validated and then
never imported.

The mock seam is deliberately `_make_hrm_request` — the HTTP boundary — and not
`check_user_permission`. Patching the latter is what would have let the original
bug through: the failure *was* the signature, so the real signature has to be
called.
"""
from unittest import mock

from django.core.cache import cache
from django.http import JsonResponse
from django.test import RequestFactory, TestCase

from .client import HRMPermissionClient
from .decorators import require_any_permission

CANDIDATES = [('item', 'bulk-upload-excel'),
              ('item', 'bulk-upload-csv'),
              ('item', 'bulk-upload-json')]


class _StubUser:
    """Just enough user for the decorator: it reads these three and nothing else."""

    is_authenticated = True
    is_superuser = False
    username = 'TCL10001'
    pk = 'TCL10001'


@require_any_permission(CANDIDATES)
def commit_view(request):
    return JsonResponse({'ok': True})


def hrm_returning(has_permission):
    """Answer the version endpoint and the check endpoint the way HRM would."""
    def _respond(endpoint, payload, *args, **kwargs):
        if 'version' in endpoint:
            return {'version': 1}
        return {'has_permission': has_permission}
    return _respond


class RequireAnyPermissionTests(TestCase):

    def setUp(self):
        cache.clear()   # decisions are cached; a leftover entry would decide the test
        self.request = RequestFactory().post('/api/inventory-management/item/bulk/x/commit/')
        self.request.user = _StubUser()

    def test_a_granted_user_is_let_through(self):
        """The regression: this returned 403 for everyone."""
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               side_effect=hrm_returning(True)):
            response = commit_view(self.request)

        self.assertEqual(response.status_code, 200)

    def test_an_ungranted_user_is_refused(self):
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               side_effect=hrm_returning(False)):
            response = commit_view(self.request)

        self.assertEqual(response.status_code, 403)

    def test_hrm_unreachable_fails_closed(self):
        """No answer and no cached answer must deny, not default to allow."""
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request', return_value=None):
            response = commit_view(self.request)

        self.assertEqual(response.status_code, 403)

    def test_it_stops_at_the_first_permission_that_answers_yes(self):
        """`any` semantics: holding one of the three formats is enough."""
        def _respond(endpoint, payload, *args, **kwargs):
            if 'version' in endpoint:
                return {'version': 1}
            # Only the third candidate is granted.
            return {'has_permission': payload.get('action_name') == 'bulk-upload-json'}

        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               side_effect=_respond):
            response = commit_view(self.request)

        self.assertEqual(response.status_code, 200)

    def test_an_unauthenticated_caller_is_refused_before_any_hrm_call(self):
        anonymous = RequestFactory().post('/x/')
        anonymous.user = type('U', (), {'is_authenticated': False, 'username': ''})()

        with mock.patch.object(HRMPermissionClient, '_make_hrm_request') as hrm:
            response = commit_view(anonymous)

        self.assertEqual(response.status_code, 401)
        hrm.assert_not_called()

    def test_check_user_permission_is_callable_without_company_id(self):
        """
        The signature guard. This is the exact call the decorator makes; before the
        fix it raised TypeError, which the decorator turned into a silent denial.
        """
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               side_effect=hrm_returning(True)):
            result = HRMPermissionClient.check_user_permission(
                user_id='TCL10001', feature='item', action='bulk-upload-excel',
            )

        self.assertIs(result, True)

    def test_the_check_is_unscoped_so_it_agrees_with_require_hrm_permission(self):
        """
        No `company_id` reaches HRM. `require_hrm_permission` without
        `company_field` sends none either, and the two decorators guard the same
        flow — if they disagreed, an upload allowed by one would be refused by the
        other on commit.
        """
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request',
                               side_effect=hrm_returning(True)) as hrm:
            commit_view(self.request)

        check_calls = [c for c in hrm.call_args_list if 'version' not in c.args[0]]
        self.assertTrue(check_calls)
        for call in check_calls:
            self.assertNotIn('company_id', call.args[1])
