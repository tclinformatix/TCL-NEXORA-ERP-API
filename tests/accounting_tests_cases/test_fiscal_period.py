from rest_framework import status
from unittest.mock import patch
from django.db import DatabaseError
from rest_framework.exceptions import ValidationError
from tests.db.base import TestBaseDatabase
from accounting.models import FiscalPeriod


class TestFiscalPeriodViewSet(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url='/api/accounting/fiscal-period/'

    def test_with_out_authentication(self):

        self.logout()
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code,status.HTTP_401_UNAUTHORIZED)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_period_success(self,mock_get_user_company):
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(self.base_url, {'company_id': str(self.company_01.id)})
        self.assertEqual(response.status_code,status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']),1)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_period_requires_company(self,mock_get_user_company):
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code,status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_list_fiscal_period_other_company_forbidden(self,mock_get_user_company):
        mock_get_user_company.return_value = self.mock_get_user_company   # companies 01 and 02
        response = self.client.get(self.base_url, {'company_id': str(self.company_03.id)})
        self.assertEqual(response.status_code,status.HTTP_403_FORBIDDEN)
        self.assertNotIn('results', response.data)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_utility_lists_fiscal_years_of_the_users_companies(self,mock_get_user_company):
        from accounting.configuration.utility_funcs.fiscal_period_funcs import FiscalPeriodUtils
        mock_get_user_company.return_value = (self.company_01, [self.company_01])
        data = FiscalPeriodUtils(request=None).utility_informations()
        ids = {str(fy['id']) for fy in data['fiscal_years']}
        self.assertEqual(ids, {str(self.fiscal_year_01.id), str(self.fiscal_year_02.id)})

    def test_fiscal_period_create_success(self):

        data = {
            'fiscal_year':str(self.fiscal_year_02.id),
            'name':'Test Fiscal Period 02',
            'start_date':'2023-01-01',
            'end_date':'2023-12-31',
            'status':'LOCKED'
        }
        response = self.client.post(f"{self.base_url}create-fiscal-period/",data)
        self.assertEqual(response.status_code,status.HTTP_201_CREATED)

    def test_get_fiscal_period_history(self):

        response = self.client.get(f"{self.base_url}get-fiscal-period-history/{str(self.fiscal_period_01.pk)}/")
        self.assertEqual(response.status_code,status.HTTP_200_OK)
        self.assertEqual(response.data['id'],str(self.fiscal_period_01.pk))

    def test_get_fiscal_period_model_history(self):
        
        response = self.client.get(f"{self.base_url}get-fiscal-period-model-history/")
        self.assertEqual(response.data['model_name'],"Fiscal Period")
        self.assertEqual(response.data['model_type'],"fiscalperiod")
        self.assertEqual(response.status_code,status.HTTP_200_OK)


    def test_fiscal_period_create_fail(self):

        self.authenticate()
        data = {
            'fiscal_year':str(self.fiscal_year_02.id),
            'name':'Test Fiscal Period 02',
            'start_date':'2025-01-01',
            'end_date':'2024-12-31',
            'status':'LOCKED'
        }
        response = self.client.post(f"{self.base_url}create-fiscal-period/",data)
        self.assertEqual(response.status_code,status.HTTP_400_BAD_REQUEST)

    def test_fiscal_period_update_success(self):
        
        self.authenticate()
        data = {
            'status':'OPEN'
        }
        response = self.client.put(f"{self.base_url}update-fiscal-period/{str(self.fiscal_period_01.id)}/",data)
        self.assertEqual(response.status_code,status.HTTP_200_OK)

    def test_fiscal_period_delete_success(self):

        self.authenticate()
        response = self.client.delete(f"{self.base_url}delete-fiscal-period/{str(self.fiscal_period_01.id)}/")
        self.assertEqual(response.status_code,status.HTTP_200_OK)
        
        not_exists = FiscalPeriod.objects.filter(pk=str(self.fiscal_period_01.pk)).exists()
        self.assertFalse(not_exists,"Does not exists")
        
