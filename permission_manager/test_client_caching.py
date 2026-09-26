"""
Caching in the HRM permission client that runs on every permission check.
"""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from permission_manager import client as permission_client
from permission_manager.client import HRMPermissionClient, UnknownCompany, resolve_hrm_company_id


class PermissionVersionRefreshTests(TestCase):

    def setUp(self):
        cache.clear()
        # The version also sits in a few-second in-process layer.
        permission_client._local_version_cache.clear()

    def test_while_another_worker_refreshes_the_last_version_is_used(self):
        cache.set(f'{permission_client.VERSION_CACHE_KEY}:last', 4, None)
        cache.add(permission_client.VERSION_REFRESH_LOCK_KEY, 1, 5)

        with mock.patch.object(HRMPermissionClient, '_make_hrm_request') as hrm:
            self.assertEqual(HRMPermissionClient.get_permission_version(), 4)

        hrm.assert_not_called()

    def test_the_refreshing_worker_stores_the_new_version_and_releases_the_lock(self):
        cache.set(f'{permission_client.VERSION_CACHE_KEY}:last', 4, None)

        with mock.patch.object(HRMPermissionClient, '_make_hrm_request', return_value={'version': 5}):
            self.assertEqual(HRMPermissionClient.get_permission_version(), 5)

        self.assertEqual(cache.get(permission_client.VERSION_CACHE_KEY), 5)
        self.assertIsNone(cache.get(permission_client.VERSION_REFRESH_LOCK_KEY))

    def test_a_cold_cache_still_asks_hrm(self):
        with mock.patch.object(HRMPermissionClient, '_make_hrm_request', return_value={'version': 2}) as hrm:
            self.assertEqual(HRMPermissionClient.get_permission_version(), 2)
        hrm.assert_called_once()


class CompanyIdResolutionTests(TestCase):

    def setUp(self):
        permission_client._hrm_company_ids.clear()

    def test_a_known_company_is_looked_up_once(self):
        with mock.patch('snapshot.models.CompanyModelSnapShot.objects') as objects:
            objects.filter.return_value.values_list.return_value.first.return_value = '12'
            first = resolve_hrm_company_id('0b6f3c1e-4a8e-4d4c-9d2f-1a2b3c4d5e6f')
            second = resolve_hrm_company_id('0b6f3c1e-4a8e-4d4c-9d2f-1a2b3c4d5e6f')

        self.assertEqual((first, second), (12, 12))
        self.assertEqual(objects.filter.call_count, 1)

    def test_an_unknown_company_is_not_remembered(self):
        with mock.patch('snapshot.models.CompanyModelSnapShot.objects') as objects:
            objects.filter.return_value.values_list.return_value.first.return_value = None
            for _ in range(2):
                with self.assertRaises(UnknownCompany):
                    resolve_hrm_company_id('0b6f3c1e-4a8e-4d4c-9d2f-1a2b3c4d5e6f')

        self.assertEqual(objects.filter.call_count, 2)

    def test_an_hrm_id_needs_no_lookup(self):
        with mock.patch('snapshot.models.CompanyModelSnapShot.objects') as objects:
            self.assertEqual(resolve_hrm_company_id('7'), 7)
        objects.filter.assert_not_called()
