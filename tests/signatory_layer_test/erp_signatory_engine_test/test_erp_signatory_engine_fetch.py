from django.apps import apps
from tests.db.base import TestBaseDatabase
from rest_framework import status

class TestERPSignatoryEngineSet(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url = '/api/system-manager/signatory-engine/'
        # Dynamically get the model
        self.ERPSignatoryEngine = apps.get_model('system_manager', 'ERPSignatoryEngine')

    def test_fetch_all_signatory_engine(self):
        """Test GET /api/system-manager/signatory-engine/ - Valid authenticated request"""
        self.authenticate()
        fetch_url = f"{self.base_url}fetch-erp-signatory-engine/"
        response = self.client.get(fetch_url)

        print("Response data:", response.data)

        self.assertIsInstance(response.data, list)
        self.assertEqual(len(response.data), 0)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_fetch_all_signatory_engine_unauthenticated(self):
        """Test GET /api/system-manager/signatory-engine/ - No authentication"""
        self.logout()
        fetch_url = f"{self.base_url}fetch-erp-signatory-engine/"
        response = self.client.get(fetch_url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
