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

    # def test_with_out_authentication(self):

    #     response = self.client.get(self.base_url)
    #     self.assertEqual(response.status_code,status.HTTP_401_UNAUTHORIZED)

    def test_list_fiscal_period_success(self):

        self.authenticate()
        response = self.client.get(f"{self.base_url}")
        self.assertEqual(response.status_code,status.HTTP_200_OK)
        self.assertEqual(len(response.data),1)

    def test_fiscal_period_utility(self):

        self.authenticate()
        response = self.client.get(f"{self.base_url}utils/")
        self.assertEqual(response.data['fiscal_years'][0]['fiscal_periods'][0]['name'],'Test Fiscal Period 01')


    def test_fiscal_period_create_success(self):

        self.authenticate()
        data = {
            'fiscal_year':str(self.fiscal_year_02.id),
            'name':'Test Fiscal Period 02',
            'start_date':'2024-01-01',
            'end_date':'2024-12-31',
            'status':'LOCKED'
        }
        response = self.client.post(f"{self.base_url}create-fiscal-period/",data)
        self.assertEqual(response.status_code,status.HTTP_201_CREATED)

    def test_fiscal_period_update_success(self):
        pass
        
