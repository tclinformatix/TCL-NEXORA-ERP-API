from django_countries import data
from rest_framework import status
from unittest.mock import patch
from django.db import DatabaseError
from rest_framework.exceptions import ValidationError
from accounting.serializers import FiscalPeriodSerializer
from audit import serializer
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
    # def test_list_fiscal_period_success(self):
    #     """
    #     List fiscal periods successfully.
    #     """
    #     # Sanity check: ensure the fiscal period exists
    #     self.assertTrue(FiscalPeriod.objects.filter(name='January 2024').exists())

    #     # Send GET request
    #     response = self.client.get(self.base_url)

    #     # Assert response
    #     self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
    #     self.assertEqual(len(response.data), 1)
    #     self.assertEqual(response.data[0]['name'], 'January 2024')

    def test_fiscal_period_create_success(self):
        """
        Create a fiscal period successfully within an active fiscal year.
        """
        # Use fiscal_year_01 (2024) which is active
        data = {
            'fiscal_year': str(self.fiscal_year_01.id),
            'name': 'Test Fiscal Period 02',
            'start_date': '2024-07-01',  # within fiscal year 2024
            'end_date': '2024-12-31',    # within fiscal year 2024
            'status': 'LOCKED'
        }

        response = self.client.post(
            f"{self.base_url}create-fiscal-period/",
            data,
            format='json'
        )

        # Assert successful creation
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(FiscalPeriod.objects.filter(name='Test Fiscal Period 02').exists())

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
        

