from rest_framework import status
from unittest.mock import patch
from django.db import DatabaseError
from rest_framework.exceptions import ValidationError
from tests.db.base import TestBaseDatabase
from accounting.models import FiscalYear


class TestFiscalYearViewSet(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url='/api/accounting/fiscal-year/'
    
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_years_success(self, mock_get_user_company):
        # Mock the get_user_company to return both companies
        mock_get_user_company.return_value = self.mock_get_user_company
        # Scoped to one company and paginated: company_01 owns fiscal years 2023 and 2024.
        response = self.client.get(self.base_url, {'company_id': str(self.company_01.id)})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data['results'], list)
        self.assertEqual(len(response.data['results']), 2)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_years_requires_company(self, mock_get_user_company):
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_years_other_company_forbidden(self, mock_get_user_company):
        mock_get_user_company.return_value = (self.company_01, [self.company_01])
        response = self.client.get(self.base_url, {'company_id': str(self.company_02.id)})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('results', response.data)
    
    def test_list_fiscal_years_unauthenticated(self):
        """Test GET /api/fiscal-years/ - No authentication"""
        # Don't authenticate
        
        self.logout()
        response = self.client.get(self.base_url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_create_fiscal_year_success(self):
        """Test POST /api/accounting/fiscal-year/create-fiscal-year/ - Success"""
        
        initial_count = FiscalYear.objects.count()
        
        # # Print the company ID to verify it's correct
        # print(f"Company ID: {self.company_01.id}")
        # print(f"Company reference_id: {self.company_01.reference_id}")
        
        # Prepare the data
        data = {
            'company': self.company_03.id,
            'start_date': '2026-01-01',
            'end_date': '2026-12-31',
            'is_active': True,
            'is_closed': False
        }
        
        response = self.client.post(
            f"{self.base_url}create-fiscal-year/",
            data=data,
            format='json'
        )
        
        # # Debug output
        # if response.status_code != status.HTTP_201_CREATED:
        #     print(f"Status Code: {response.status_code}")
        #     print(f"Response Data: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(FiscalYear.objects.count(), initial_count + 1)
        self.assertIn('id', response.data)
    
    def test_create_fiscal_year_unauthenticated(self):
        """Test POST /api/fiscal-years/create-fiscal-year/ - No authentication"""

        self.logout()
        response = self.client.post(f"{self.base_url}create-fiscal-year/")
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    
    def test_update_fiscal_year_success(self):
        """Test PUT /api/fiscal-years/update-fiscal-year/{pk}/ - Success"""
        
        pk = self.fiscal_year_01.id
        update_data = {'is_active': False}
        
        response = self.client.put(
            f"{self.base_url}update-fiscal-year/{pk}/",
            data=update_data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
    
    def test_update_fiscal_year_unauthenticated(self):
        """Test PUT /api/fiscal-years/update-fiscal-year/{pk}/ - No authentication"""
        # Don't authenticate
        
        self.logout()
        pk = self.fiscal_year_01.id
        update_data = {'is_active': False}
        
        response = self.client.put(
            f"{self.base_url}update-fiscal-year/{pk}/",
            data=update_data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_update_fiscal_year_validation_error(self):
        """Test PUT /api/fiscal-years/update-fiscal-year/{pk}/ - Validation error"""
        
        pk = self.fiscal_year_01.id
        
        with patch('accounting.configuration.utility_funcs.fiscal_year_funcs.FiscalYearUtils.update_fiscal_year') as mock:
            mock.side_effect = ValidationError({'date': 'Invalid date range'})
            
            response = self.client.put(
                f"{self.base_url}update-fiscal-year/{pk}/",
                data={'is_active': False},
                format='json'
            )
            
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('error', response.data)
    
    
    def test_delete_fiscal_year_success(self):
        """Test DELETE /api/fiscal-years/delete-fiscal-year/{pk}/ - Success"""
    
        pk = self.fiscal_year_02.id
        
        response = self.client.delete(f"{self.base_url}delete-fiscal-year/{pk}/")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('message', response.data)
    
    def test_delete_fiscal_year_unauthenticated(self):
        """Test DELETE /api/fiscal-years/delete-fiscal-year/{pk}/ - No authentication"""
        # Don't authenticate
        
        self.logout()
        pk = self.fiscal_year_02.id
        
        response = self.client.delete(f"{self.base_url}delete-fiscal-year/{pk}/")
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_delete_fiscal_year_not_found(self):
        """Test DELETE - Not found returns 500 (should be 404)"""
        
        non_existent_pk = "550e8400-e29b-41d4-a716-446655440000"
        
        response = self.client.delete(f"{self.base_url}delete-fiscal-year/{non_existent_pk}/")
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn('error', response.data)
    
    def test_delete_fiscal_year_database_error(self):
        """Test DELETE /api/fiscal-years/delete-fiscal-year/{pk}/ - Database error"""
        
        pk = self.fiscal_year_02.id
        
        with patch('accounting.configuration.utility_funcs.fiscal_year_funcs.FiscalYearUtils.delete_fiscal_year') as mock:
            mock.side_effect = DatabaseError("Connection failed")
            
            response = self.client.delete(f"{self.base_url}delete-fiscal-year/{pk}/")
            
            self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
            self.assertIn('error', response.data)
    
    
    def test_get_fiscal_year_history_success(self):
        """Test GET /api/fiscal-years/get-fiscal-year-history/{pk}/ - Success"""
        
        pk = self.fiscal_year_01.id
        
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{pk}/")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, (list, dict))
    
    def test_get_fiscal_year_history_unauthenticated(self):
        """Test GET /api/fiscal-years/get-fiscal-year-history/{pk}/ - No authentication"""
        # Don't authenticate
        
        self.logout()
        pk = self.fiscal_year_01.id
        
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{pk}/")
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_get_fiscal_year_history_not_found(self):
        """Test GET history - Not found returns 500 (should be 404)"""
        
        non_existent_pk = "550e8400-e29b-41d4-a716-446655440000"
        
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{non_existent_pk}/")
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn('error', response.data)

    def test_get_fiscal_year_history_unauthorized(self):
        """Test GET /api/accounting/fiscal-year/get-fiscal-year-history/{pk}/ for all cases"""
        
        self.logout()
        pk = self.fiscal_year_01.id
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{pk}/")
        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )
    
    def test_get_fiscal_year_history_authorized(self):
        
        pk = self.fiscal_year_01.id
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{pk}/")
        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )
        self.assertIsInstance(response.data, (list, dict))

    def test_get_fiscal_year_history_non_existance(self):

        non_existent_pk = "550e8400-e29b-41d4-a716-446655440000"
        response = self.client.get(f"{self.base_url}get-fiscal-year-history/{non_existent_pk}/")
        self.assertIn(
            response.status_code,
            [status.HTTP_404_NOT_FOUND, status.HTTP_500_INTERNAL_SERVER_ERROR]
        )
        self.assertIn('error', response.data)
    
    def test_get_fiscal_year_model_history(self):

        response = self.client.get(f"{self.base_url}get-fiscal-year-model-history/")
        self.assertEqual(response.data.get('model_name'),'Fiscal Year')

        self.assertEqual(response.data.get('model_type'),'fiscalyear')

class TestAccountingConfigUtilityScope(TestBaseDatabase):
    """The accounting-configuration utils endpoint reports per-company figures."""

    url = '/api/accounting/accounting-utils/accounting-configuration/utils/'

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_own_company_figures(self, mock_get_user_company):
        mock_get_user_company.return_value = (self.company_01, [self.company_01])
        response = self.client.get(self.url, {'company_id': str(self.company_01.id), 'statistics': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['statistics']['fiscal_year_count'], 2)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_other_company_forbidden(self, mock_get_user_company):
        mock_get_user_company.return_value = (self.company_01, [self.company_01])
        response = self.client.get(self.url, {'company_id': str(self.company_02.id), 'statistics': 'true'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('statistics', response.data)
