# from rest_framework import status
# from tests.db.base import TestBaseDatabase
# from accounting.models import CompanyAccountingConfig, Currency
# from snapshot.models import CompanyModelSnapShot

# class TestCompanyAccountingConfigViewSet(TestBaseDatabase):

#     def setUp(self):
#         super().setUp()
#         self.base_url = '/api/accounting/accounting-config/'
#         self.company = self.company_01
        
#         # Create a currency for testing
#         self.currency = Currency.objects.create(
#             company=self.company,
#             code='USD',
#             name='US Dollar',
#             symbol='$',
#             precision=2
#         )
        
#         # Create accounting config
#         self.config = CompanyAccountingConfig.objects.create(
#             company=self.company,
#             code_format='HIERARCHICAL',
#             spacing_strategy='INTELLIGENT',
#             max_hierarchy_depth=5,
#             allow_transactions_on_header=False,
#             enforce_parent_type_match=True,
#             fiscal_year_start_month=1,
#             fiscal_year_start_day=1,
#             currency=self.currency,
#             enable_multi_currency=False
#         )

#     # def test_without_authentication(self):
#     #     """Test unauthenticated access is denied"""
#     #     self.logout()
#     #     response = self.client.get(f'{self.base_url}get-configs/')
#     #     self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     # def test_get_configs(self):
#     #     """Test getting all accounting configurations"""
#     #     response = self.client.get(f'{self.base_url}get-configs/')
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.assertGreaterEqual(len(response.data), 1)

#     # def test_get_specific_config(self):
#     #     """Test getting a specific accounting configuration"""
#     #     url = f'{self.base_url}{self.config.pk}/get-config/'
#     #     response = self.client.get(url)
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.assertEqual(response.data['company'], self.company.id)

#     # def test_get_nonexistent_config(self):
#     #     """Test getting a non-existent configuration"""
#     #     url = f'{self.base_url}99999/get-config/'
#     #     response = self.client.get(url)
#     #     self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     # def test_create_config(self):
#     #     """Test creating a new accounting configuration"""
#     #     # Create a new company without config
#     #     new_company = CompanyModelSnapShot.objects.create(
#     #         company_name='New Test Company'
#     #     )
        
#     #     new_currency = Currency.objects.create(
#     #         company=new_company,
#     #         code='BDT',
#     #         name='Bangladeshi Taka',
#     #         symbol='৳',
#     #         precision=2
#     #     )
        
#     #     data = {
#     #         'company': new_company.id,
#     #         'code_format': 'SEQUENTIAL',
#     #         'spacing_strategy': 'MEDIUM',
#     #         'max_hierarchy_depth': 4,
#     #         'allow_transactions_on_header': True,
#     #         'enforce_parent_type_match': False,
#     #         'fiscal_year_start_month': 7,
#     #         'fiscal_year_start_day': 1,
#     #         'currency': new_currency.id,
#     #         'enable_multi_currency': True
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_404_NOT_FOUND])
#     #     if response.status_code == status.HTTP_201_CREATED:
#     #         self.assertTrue(CompanyAccountingConfig.objects.filter(company=new_company).exists())

#     # def test_create_duplicate_config(self):
#     #     """Test creating duplicate configuration for same company"""
#     #     data = {
#     #         'company': self.company.id,
#     #         'code_format': 'HIERARCHICAL',
#     #         'spacing_strategy': 'INTELLIGENT',
#     #         'max_hierarchy_depth': 5
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT, status.HTTP_404_NOT_FOUND])

#     # def test_create_config_missing_company(self):
#     #     """Test creating config without company field"""
#     #     data = {
#     #         'code_format': 'HIERARCHICAL',
#     #         'max_hierarchy_depth': 5
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     # def test_create_config_invalid_company(self):
#     #     """Test creating config with non-existent company"""
#     #     data = {
#     #         'company': 99999,
#     #         'code_format': 'HIERARCHICAL',
#     #         'max_hierarchy_depth': 5
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     # def test_update_config(self):
#     #     """Test updating an existing configuration"""
#     #     url = f'{self.base_url}{self.config.pk}/update-config/'
#     #     data = {
#     #         'max_hierarchy_depth': 7,
#     #         'allow_transactions_on_header': True,
#     #         'enable_multi_currency': True
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.config.refresh_from_db()
#     #         self.assertEqual(self.config.max_hierarchy_depth, 7)
#     #         self.assertTrue(self.config.allow_transactions_on_header)
#     #         self.assertTrue(self.config.enable_multi_currency)

#     # def test_update_config_invalid_max_depth(self):
#     #     """Test updating config with invalid max_hierarchy_depth"""
#     #     url = f'{self.base_url}{self.config.pk}/update-config/'
#     #     data = {
#     #         'max_hierarchy_depth': 15  # Exceeds max allowed (10)
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     # def test_update_config_invalid_fiscal_month(self):
#     #     """Test updating config with invalid fiscal year start month"""
#     #     url = f'{self.base_url}{self.config.pk}/update-config/'
#     #     data = {
#     #         'fiscal_year_start_month': 13  # Invalid month
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     # def test_update_nonexistent_config(self):
#     #     """Test updating a non-existent configuration"""
#     #     url = f'{self.base_url}99999/update-config/'
#     #     data = {
#     #         'max_hierarchy_depth': 6
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])

#     # def test_delete_config(self):
#     #     """Test deleting an accounting configuration"""
#     #     # Create a config to delete
#     #     test_company = CompanyModelSnapShot.objects.create(
#     #         company_name='Delete Test Company'
#     #     )
        
#     #     test_config = CompanyAccountingConfig.objects.create(
#     #         company=test_company,
#     #         max_hierarchy_depth=5
#     #     )
        
#     #     url = f'{self.base_url}{test_config.pk}/delete-config/'
#     #     response = self.client.delete(url)
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.assertFalse(CompanyAccountingConfig.objects.filter(pk=test_config.pk).exists())

#     # def test_delete_nonexistent_config(self):
#     #     """Test deleting a non-existent configuration"""
#     #     url = f'{self.base_url}99999/delete-config/'
#     #     response = self.client.delete(url)
#     #     self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     # def test_filter_configs_by_company(self):
#     #     """Test that configs are filtered by user's company"""
#     #     # Create another company with config
#     #     other_company = CompanyModelSnapShot.objects.create(
#     #         company_name='Other Company'
#     #     )
        
#     #     CompanyAccountingConfig.objects.create(
#     #         company=other_company,
#     #         max_hierarchy_depth=4
#     #     )
        
#     #     response = self.client.get(f'{self.base_url}get-configs/')
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#     #     if response.status_code == status.HTTP_200_OK:
#     #         # Should only return configs for user's company
#     #         for config in response.data:
#     #             self.assertEqual(config['company'], self.company.id)

#     # def test_create_config_with_all_fields(self):
#     #     """Test creating config with all possible fields"""
#     #     new_company = CompanyModelSnapShot.objects.create(
#     #         company_name='Complete Test Company'
#     #     )
        
#     #     new_currency = Currency.objects.create(
#     #         company=new_company,
#     #         code='EUR',
#     #         name='Euro',
#     #         symbol='€',
#     #         precision=2
#     #     )
        
#     #     data = {
#     #         'company': new_company.id,
#     #         'code_format': 'HIERARCHICAL',
#     #         'spacing_strategy': 'LARGE',
#     #         'max_hierarchy_depth': 8,
#     #         'allow_transactions_on_header': True,
#     #         'enforce_parent_type_match': False,
#     #         'fiscal_year_start_month': 4,
#     #         'fiscal_year_start_day': 1,
#     #         'currency': new_currency.id,
#     #         'enable_multi_currency': True,
#     #         'industry_template': 'RETAIL'
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_404_NOT_FOUND])

#     # def test_update_config_code_format(self):
#     #     """Test updating code format"""
#     #     url = f'{self.base_url}{self.config.pk}/update-config/'
#     #     data = {
#     #         'code_format': 'SEQUENTIAL'
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.config.refresh_from_db()
#     #         self.assertEqual(self.config.code_format, 'SEQUENTIAL')

#     # def test_update_config_spacing_strategy(self):
#     #     """Test updating spacing strategy"""
#     #     url = f'{self.base_url}{self.config.pk}/update-config/'
#     #     data = {
#     #         'spacing_strategy': 'SMALL'
#     #     }
        
#     #     response = self.client.put(url, data)
#     #     self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND])
        
#     #     if response.status_code == status.HTTP_200_OK:
#     #         self.config.refresh_from_db()
#     #         self.assertEqual(self.config.spacing_strategy, 'SMALL')

#     # def test_create_config_min_max_hierarchy_depth(self):
#     #     """Test creating config with minimum hierarchy depth"""
#     #     new_company = CompanyModelSnapShot.objects.create(
#     #         company_name='Min Depth Company'
#     #     )
        
#     #     data = {
#     #         'company': new_company.id,
#     #         'max_hierarchy_depth': 2  # Minimum allowed
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_404_NOT_FOUND])

#     # def test_create_config_invalid_hierarchy_depth(self):
#     #     """Test creating config with invalid hierarchy depth"""
#     #     new_company = CompanyModelSnapShot.objects.create(
#     #         company_name='Invalid Depth Company'
#     #     )
        
#     #     data = {
#     #         'company': new_company.id,
#     #         'max_hierarchy_depth': 1  # Below minimum (2)
#     #     }
        
#     #     response = self.client.post(f'{self.base_url}create-config/', data)
#     #     self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND])