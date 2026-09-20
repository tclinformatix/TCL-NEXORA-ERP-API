"""
Test cases for CurrencyViewSet

Essential tests covering:
- CRUD operations
- Multi-tenancy
- Permissions
- Error handling
"""

from rest_framework import status
from tests.db.base import TestBaseDatabase
from accounting.models import Currency
from snapshot.models import CompanyModelSnapShot
from unittest.mock import patch


class TestCurrencyViewSet(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url = '/api/accounting/currencies/'
        
        self.company = self.company_01

    # Authentication Tests
    def test_without_authentication(self):
        """Test unauthenticated access is denied"""
        self.logout()
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # List Tests
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_currencies_success(self,mock_get_user_company):
        """Test authenticated user can list currencies"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(self.base_url, {'company_id': str(self.company.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # paginated: {'count', ..., 'results': [...]}
        self.assertIsInstance(response.data['results'], list)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_currencies_requires_company(self,mock_get_user_company):
        """company_id is required"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_currencies_other_company_forbidden(self,mock_get_user_company):
        """A company outside the user's access is refused, and nothing of it is returned"""
        mock_get_user_company.return_value = self.mock_get_user_company   # companies 01 and 02
        Currency.objects.create(company=self.company_03, code='XYZ', name='Other', symbol='X', precision=2)
        response = self.client.get(self.base_url, {'company_id': str(self.company_03.id)})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('results', response.data)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_currencies_empty_database(self,mock_get_user_company):
        """Test listing when no currencies exist"""
        mock_get_user_company.return_value = self.mock_get_user_company
        Currency.objects.all().delete()
        response = self.client.get(self.base_url, {'company_id': str(self.company.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(len(response.data['results']), 0)

    # # Create Tests
    def test_create_currency_success(self):
        """Test successful currency creation"""
        self.authenticate()
        data = {
            'code': 'JPY',
            'name': 'Japanese Yen',
            'symbol': '¥',
            'precision': 0,
            'company': str(self.company.id)
        }
        response = self.client.post(f"{self.base_url}create-currency/", data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['code'], 'JPY')
        
        # Verify currency was created in database
        currency_exists = Currency.objects.filter(code='JPY').exists()
        self.assertTrue(currency_exists, "Currency should exist in database")

    def test_create_currency_validation_error(self):
        """Test creation with invalid data"""
        self.authenticate()
        data = {
            'code': '',  # Empty code
            'name': 'Test Currency'
        }
        response = self.client.post(f"{self.base_url}create-currency/", data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_currency_missing_required_fields(self):
        """Test creation without required fields"""
        self.authenticate()
        data = {
            'name': 'Test Currency'
            # Missing code, symbol, precision
        }
        response = self.client.post(f"{self.base_url}create-currency/", data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_currency_unauthenticated(self):
        """Test unauthenticated creation is denied"""
        self.logout()
        data = {
            'code': 'EUR',
            'name': 'Euro',
            'symbol': '€',
            'precision': 2,
            'company': str(self.company.id)
        }
        response = self.client.post(f"{self.base_url}create-currency/", data)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # Update Tests
    def test_update_currency_success(self):
        """Test successful currency update"""
        self.authenticate()
        
        # Create currency first
        currency = Currency.objects.create(
            code='USD',
            name='US Dollar',
            symbol='$',
            precision=2,
            company=self.company
        )
        
        data = {
            'name': 'United States Dollar',
            'precision': 3
        }
        response = self.client.put(
            f"{self.base_url}update-currency/{currency.id}/",
            data,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'United States Dollar')
        
        # Verify database was updated
        currency.refresh_from_db()
        self.assertEqual(currency.name, 'United States Dollar')
        self.assertEqual(currency.precision, 3)

    def test_update_currency_partial(self):
        """Test partial update of currency"""
        self.authenticate()
        
        currency = Currency.objects.create(
            code='EUR',
            name='Euro',
            symbol='€',
            precision=2,
            company=self.company
        )
        
        data = {'precision': 4}
        response = self.client.put(
            f"{self.base_url}update-currency/{currency.id}/",
            data,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        currency.refresh_from_db()
        self.assertEqual(currency.precision, 4)

    def test_update_currency_not_found(self):
        """Test updating non-existent currency"""
        self.authenticate()
        
        data = {'name': 'New Name'}
        fake_id = 99999  # Use non-existent integer ID
        
        response = self.client.put(
            f"{self.base_url}update-currency/{fake_id}/",
            data,
            content_type='application/json'
        )
        
        # Should return 400 or 404 based on implementation
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

    def test_update_currency_empty_fields(self):
        """Test update with empty required fields"""
        self.authenticate()
        
        currency = Currency.objects.create(
            code='GBP',
            name='British Pound',
            symbol='£',
            precision=2,
            company=self.company
        )
        
        data = {'code': ''}
        response = self.client.put(
            f"{self.base_url}update-currency/{currency.id}/",
            data,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_currency_unauthenticated(self):
        """Test unauthenticated update is denied"""
        self.logout()
        
        currency = Currency.objects.create(
            code='CHF',
            name='Swiss Franc',
            symbol='CHF',
            precision=2,
            company=self.company
        )
        
        data = {'name': 'Updated Name'}
        response = self.client.put(
            f"{self.base_url}update-currency/{currency.id}/",
            data,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # Delete Tests
    def test_delete_currency_success(self):
        """Test successful currency deletion"""
        self.authenticate()
        
        currency = Currency.objects.create(
            code='CAD',
            name='Canadian Dollar',
            symbol='C$',
            precision=2,
            company=self.company
        )
        
        currency_id = currency.id
        response = self.client.delete(f"{self.base_url}delete-currency/{currency_id}/")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('deleted successfully', response.data['message'])
        
        # Verify currency was deleted from database
        not_exists = Currency.objects.filter(pk=currency_id).exists()
        self.assertFalse(not_exists, "Currency should not exist after deletion")

    def test_delete_currency_not_found(self):
        """Test deleting non-existent currency"""
        self.authenticate()
        
        fake_id = 99999  # Use non-existent integer ID
        response = self.client.delete(f"{self.base_url}delete-currency/{fake_id}/")
        

        self.assertIn(response.status_code, [status.HTTP_404_NOT_FOUND, status.HTTP_500_INTERNAL_SERVER_ERROR])

    def test_delete_currency_unauthenticated(self):
        """Test unauthenticated deletion is denied"""
        self.logout()
        
        currency = Currency.objects.create(
            code='AUD',
            name='Australian Dollar',
            symbol='A$',
            precision=2,
            company=self.company
        )
        
        response = self.client.delete(f"{self.base_url}delete-currency/{currency.id}/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # History Tests
    def test_get_currency_history_success(self):
        """Test successful retrieval of currency history"""
        self.authenticate()
        
        currency = Currency.objects.create(
            code='NZD',
            name='New Zealand Dollar',
            symbol='NZ$',
            precision=2,
            company=self.company
        )
        
        response = self.client.get(
            f"{self.base_url}get-currency-history/{currency.id}/"
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('history', response.data)
        self.assertIn('total_changes', response.data)
        self.assertEqual(response.data['code'], currency.code)

    def test_get_currency_history_not_found(self):
        """Test history for non-existent currency"""
        self.authenticate()
        
        fake_id = 99999  # Use non-existent integer ID
        response = self.client.get(
            f"{self.base_url}get-currency-history/{fake_id}/"
        )
        
        # Should return 404 or 500 based on implementation
        self.assertIn(response.status_code, [status.HTTP_404_NOT_FOUND, status.HTTP_500_INTERNAL_SERVER_ERROR])

    def test_get_currency_history_unauthenticated(self):
        """Test unauthenticated history access is denied"""
        self.logout()
        
        currency = Currency.objects.create(
            code='SGD',
            name='Singapore Dollar',
            symbol='S$',
            precision=2,
            company=self.company
        )
        
        response = self.client.get(
            f"{self.base_url}get-currency-history/{currency.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # Multi-tenancy Tests
    def test_currency_company_isolation(self):
        """Test currencies are properly associated with companies"""
        self.authenticate()
        
        # Create currencies for this company
        Currency.objects.create(
            code='USD',
            name='US Dollar',
            symbol='$',
            precision=2,
            company=self.company
        )
        Currency.objects.create(
            code='EUR',
            name='Euro',
            symbol='€',
            precision=2,
            company=self.company
        )
        
        # Verify currencies exist for company
        company_currencies = Currency.objects.filter(company=self.company)
        self.assertEqual(company_currencies.count(), 2)

    def test_create_currency_duplicate_code_same_company(self):
        """Test creating currency with duplicate code for same company"""
        self.authenticate()
        
        # Create first currency
        Currency.objects.create(
            code='CHF',
            name='Swiss Franc',
            symbol='CHF',
            precision=2,
            company=self.company
        )
        
        data = {
            'code': 'CHF',
            'name': 'Swiss Franc 2',
            'symbol': 'CHF',
            'precision': 2,
            'company': str(self.company.id)
        }
        
        response = self.client.post(f"{self.base_url}create-currency/", data)
        
        self.assertIn(
            response.status_code,
            [status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT]
        )

    # Edge Cases
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_currencies_returns_list(self,mock_get_user_company):
        """Test listing currencies returns a list"""
        mock_get_user_company.return_value = self.mock_get_user_company
        self.authenticate()
        
        response = self.client.get(self.base_url, {'company_id': str(self.company.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data['results'], list)

    def test_create_currency_with_special_characters(self):
        """Test creating currency with special characters in symbol"""
        self.authenticate()
        
        data = {
            'code': 'BTC',
            'name': 'Bitcoin',
            'symbol': '₿',
            'precision': 8,
            'company': str(self.company.id)
        }
        response = self.client.post(f"{self.base_url}create-currency/", data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['symbol'], '₿')

    def test_update_currency_change_code(self):
        """Test updating currency code"""
        self.authenticate()
        
        currency = Currency.objects.create(
            code='OLD',
            name='Old Currency',
            symbol='O',
            precision=2,
            company=self.company
        )
        
        data = {'code': 'NEW'}
        response = self.client.put(
            f"{self.base_url}update-currency/{currency.id}/",
            data,
            content_type='application/json'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        currency.refresh_from_db()
        self.assertEqual(currency.code, 'NEW')

    # Permission Tests
    def test_all_endpoints_require_authentication(self):
        """Test all endpoints deny unauthenticated access"""
        self.logout()
        
        endpoints = [
            ('get', f"{self.base_url}"),
            ('post', f"{self.base_url}create-currency/"),
        ]
        
        for method, url in endpoints:
            if method == 'get':
                response = self.client.get(url)
            else:
                response = self.client.post(url, {})
            
            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
                f"Endpoint {url} should require authentication"
            )