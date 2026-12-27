"""
Every procurement / receiving / billing endpoint answers 403 to a caller without the
feature permission — including the lookup ("utils") endpoints, payables and exports that
used to be open to any logged-in user — and checks the features of the pages that call it.
"""
import uuid
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

ANY_ID = uuid.uuid4()

TOKEN = {
    'valid': True, 'user_id': 'PERM-EMP-001', 'username': 'perm_user', 'email': 'p@test.com',
    'employee_id': 'PERM-EMP-001', 'company_reference_id': '1', 'is_admin': False,
    'is_blocked': False, 'is_verified': True, 'is_active': True, 'is_staff': False,
    'is_superuser': False, 'permissions': [], 'groups': [],
}

# (method, url, the (feature, action) pairs the gate accepts)
GATES = [
    # Receipts, bills, debit notes: the maker-checker actions
    ('post', f'/api/inventory-management/receiving/grn/{ANY_ID}/submit-approval/',
     {('manage-meterials-received', 'submit')}),
    ('post', f'/api/inventory-management/receiving/grn/{ANY_ID}/reverse/',
     {('manage-meterials-received', 'reverse')}),
    ('post', '/api/procurement/vendor-bill/create/', {('vendor-bill', 'create')}),
    ('post', f'/api/procurement/vendor-bill/{ANY_ID}/submit-approval/', {('vendor-bill', 'submit')}),
    ('post', f'/api/procurement/vendor-bill/{ANY_ID}/reverse/', {('vendor-bill', 'reverse')}),
    # Formerly open
    ('get', '/api/procurement/procurement-accounting-config/utils/',
     {('procurement-accounting-config', 'view'), ('procurement-accounting-config', 'create'),
      ('procurement-accounting-config', 'update'), ('accounting-configuration', 'view')}),
    ('get', '/api/procurement/utils/po/utils/',
     {('purchase-order', 'view'), ('purchase-order', 'create'), ('purchase-order', 'update')}),
    ('get', '/api/procurement/utils/rfq/utils/',
     {('request-for-quotation', 'view'), ('request-for-quotation', 'create'), ('request-for-quotation', 'update')}),
    ('get', '/api/procurement/utils/comparision-cs/utils/',
     {('comparative-statement', 'view'), ('comparative-statement', 'create'), ('comparative-statement', 'update')}),
    ('get', '/api/requisition-management/requisition-management-utils/informations/utils/',
     {('requisition-list', 'view'), ('approved-requisitions', 'view')}),
    ('get', '/api/requisition-management/requisition-management-utils/lines/informations/utils/',
     {('requisition-list', 'view')}),
    ('get', '/api/requisition-management/requisition-management-utils/summary-header/informations/utils/',
     {('requisition-summarizer', 'view'), ('daily-site-requisitions', 'view'), ('top-sheet', 'view')}),
    ('get', '/api/procurement/utils/requisition-raised-for-po/utils/',
     {('raised-requisitions-for-purchase', 'view'), ('raised-requisitions-for-purchase', 'create')}),
    ('get', '/api/requisition-management/item-requisition-history-export/pdf/',
     {('requisition-list', 'view'), ('approved-requisitions', 'view'), ('requisition-reports', 'export')}),
]


class PermissionGateTests(TestCase):

    def setUp(self):
        for target, value in (
            ('authentication.client.HRMAuthClient.validate_token', TOKEN),
            ('authentication.user_handler.UserHandler.prepare_user_data', {'user_id': 'PERM-EMP-001'}),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer perm-test')

    def test_denied_callers_get_403_and_the_page_features_are_checked(self):
        for method, url, expected in GATES:
            with self.subTest(url=url), patch(
                'permission_manager.client.HRMPermissionClient.check_user_permission', return_value=False,
            ) as check:
                response = getattr(self.client, method)(url, {}, format='json')
                self.assertEqual(response.status_code, 403, url)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in check.call_args_list}
                self.assertEqual(checked, expected)

    def test_one_matching_permission_is_enough(self):
        def only_accounting(**kwargs):
            return (kwargs['feature'], kwargs['action']) == ('accounting-configuration', 'view')

        with patch('permission_manager.client.HRMPermissionClient.check_user_permission', side_effect=only_accounting):
            response = self.client.get('/api/procurement/procurement-accounting-config/utils/')
        self.assertNotEqual(response.status_code, 403)
