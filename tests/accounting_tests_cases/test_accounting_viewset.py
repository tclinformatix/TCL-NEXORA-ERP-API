# from rest_framework import status
# from tests.db.base import TestBaseDatabase
# from unittest.mock import patch
# from accounting.models import Account,Currency,CompanyAccountingConfig


# class TestAccountViewset(TestBaseDatabase):

#     def setUp(self):
#         super().setUp()
#         self.base_url = '/api/accounting/account/'      

#         self.currency = Currency.objects.create(
#             company=self.company_01,
#             code='BDT',
#             name='Bangladeshi Taka',
#             symbol='৳',
#             precision=2
#         )
        
#         # Create accounting config
#         self.config = CompanyAccountingConfig.objects.create(
#             company=self.company_01,
#             currency=self.currency,
#             code_format='HIERARCHICAL',
#             spacing_strategy='INTELLIGENT',
#             max_hierarchy_depth=5,
#             enforce_parent_type_match=False
#         )
        
#         # Create sample accounts
#         self.asset_account = Account.objects.create(
#             company=self.company_01,
#             name='Assets',
#             code='1000',
#             account_type='ASSET',
#             normal_balance='DEBIT',
#             is_header=True,
#             created_by_user_type='CLI',
#             updated_by_user_type='CLI'
#         )
        
#         self.child_account = Account.objects.create(
#             company=self.company_01,
#             name='Cash',
#             code='1100',
#             account_type='ASSET',
#             normal_balance='DEBIT',
#             parent=self.asset_account,
#             created_by_user_type='CLI',
#             updated_by_user_type='CLI'
#         )
        
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_accounts_success(self,mock_get_user_company):
#         """Test successful retrieval of all accounts"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}get-accounts/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIsInstance(response.data, dict)
#         self.assertGreaterEqual(len(response.data), 2)

#     def test_get_accounts_unauthorized(self):
#         """Test get accounts without authentication"""
#         self.logout()
#         response = self.client.get(f'{self.base_url}get-accounts/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET SINGLE ACCOUNT TESTS
#     def test_get_account_success(self):
#         """Test successful retrieval of single account"""
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-account/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['id'], self.asset_account.id)
#         self.assertEqual(response.data['name'], 'Assets')

#     def test_get_account_not_found(self):
#         """Test get account with invalid ID"""
#         response = self.client.get(f'{self.base_url}99999/get-account/')
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_get_account_unauthorized(self):
#         """Test get account without authentication"""
#         self.logout()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-account/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # CREATE ACCOUNT TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_create_account_success(self,mock_get_user_company):
#         """Test successful account creation"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {
#             'name': 'Bank Account',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT',
#             'description': 'Bank accounts',
#             'is_active': True,
#             'is_header': False
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_201_CREATED)
#         self.assertEqual(response.data['name'], 'Bank Account')
#         self.assertTrue(Account.objects.filter(name='Bank Account').exists())
    
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_create_account_with_parent(self,mock_get_user_company):
#         """Test creating account with parent"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {
#             'name': 'Petty Cash',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT',
#             'parent': self.asset_account.id,
#             'is_active': True,
#             'is_header': False
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_201_CREATED)
#         self.assertEqual(response.data['parent'], self.asset_account.id)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_create_account_missing_required_fields(self,mock_get_user_company):
#         """Test create account with missing required fields"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {'account_type': 'ASSET'}
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_create_account_invalid_type(self,mock_get_user_company):
#         """Test create account with invalid account type"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {
#             'name': 'Invalid Account',
#             'account_type': 'INVALID_TYPE',
#             'normal_balance': 'DEBIT'
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_create_account_duplicate_code(self,mock_get_user_company):
#         """Test create account with duplicate code"""
#         mock_get_user_company.return_value= self.mock_get_user_company
#         data = {
#             'name': 'Duplicate Code Account',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT',
#             'code': self.asset_account.code,
#             'is_active': True,
#             'is_header': True
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        
#         # Print the actual error to debug
#         if response.status_code == 500:
#             print(f"Error details: {response.data}")
#             print(f"Expected 400, got 500")
        
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_create_account_unauthorized(self):
#         """Test create account without authentication"""
#         self.logout()
#         data = {
#             'name': 'Test',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT'
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # UPDATE ACCOUNT TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_update_account_success(self,mock_get_user_company):
#         """Test successful account update"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {'name': 'Updated Assets'}
#         response = self.client.put(f'{self.base_url}update-account/{self.asset_account.id}/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['name'], 'Updated Assets')
# # <<<<<<< HEAD

# # =======
    
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_update_account_partial(self,mock_get_user_company):
#         """Test partial update of account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {'description': 'New description'}
#         response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['description'], 'New description')

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_update_account_not_found(self,mock_get_user_company):
#         """Test update non-existent account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         data = {'name': 'Updated'}
#         response = self.client.put(f'{self.base_url}99999/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_update_account_unauthorized(self,mock_get_user_company):
#         """Test update account without authentication"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         self.logout()
#         data = {'name': 'Updated'}
#         response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
# # >>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152

#     #DELETE ACCOUNT TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_delete_account_success(self,mock_get_user_company):
#         """Test successful account deletion"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         account = Account.objects.create(
#             company=self.company_01,
#             name='To Delete',
#             account_type='EXPENSE',
#             normal_balance='DEBIT',
#             created_by_user_type='CLI',
#             updated_by_user_type='CLI'
#         )
#         response = self.client.delete(f'{self.base_url}{account.id}/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertFalse(Account.objects.filter(id=account.id).exists())

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_delete_account_with_children(self,mock_get_user_company):
#         """Test delete account that has children"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.delete(f'{self.base_url}{self.asset_account.id}/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
#         self.assertTrue(Account.objects.filter(id=self.asset_account.id).exists())

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_delete_account_not_found(self,mock_get_user_company):
#         """Test delete non-existent account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.delete(f'{self.base_url}99999/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_delete_account_unauthorized(self,mock_get_user_company):
#         """Test delete account without authentication"""
#         self.logout()
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.delete(f'{self.base_url}{self.child_account.id}/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET HIERARCHY TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_hierarchy_success(self,mock_get_user_company):
#         """Test successful hierarchy retrieval"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}{self.child_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('full_path', response.data)
#         self.assertIn('level', response.data)
#         self.assertIn('Assets', response.data['full_path'])

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_hierarchy_root_account(self,mock_get_user_company):
#         """Test hierarchy for root account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['level'], 0)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_hierarchy_not_found(self,mock_get_user_company):
#         """Test hierarchy for non-existent account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}99999/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_hierarchy_unauthorized(self,mock_get_user_company):
#         """Test get hierarchy without authentication"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET DESCENDANTS TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_descendants_success(self,mock_get_user_company):
#         """Test successful descendants retrieval"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('descendants', response.data)
#         self.assertIn('total_descendants', response.data)
#         self.assertGreaterEqual(response.data['total_descendants'], 1)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_descendants_no_children(self,mock_get_user_company):
#         """Test descendants for account with no children"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}{self.child_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['total_descendants'], 0)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_descendants_not_found(self,mock_get_user_company):
#         """Test descendants for non-existent account"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}99999/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_get_descendants_unauthorized(self):
#         """Test get descendants without authentication"""
#         self.logout()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET TREE TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_tree_success(self,mock_get_user_company):
#         """Test successful tree retrieval"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('tree', response.data)
#         self.assertIsInstance(response.data['tree'], list)

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_tree_structure(self,mock_get_user_company):
#         """Test tree structure contains children"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         tree = response.data['tree']
#         has_children = any(len(node.get('children', [])) > 0 for node in tree)
#         self.assertTrue(has_children, "Tree should contain at least one account with children")

#     def test_get_tree_unauthorized(self):
#         """Test get tree without authentication"""
#         self.logout()
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET DETAILED TREE TESTS
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_tree_detailed_success(self,mock_get_user_company):
#         """Test successful detailed tree retrieval"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}get-tree-detailed/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('data', response.data)
#         self.assertIn('company', response.data['data'])
#         self.assertIn('statistics', response.data['data'])
#         self.assertIn('tree', response.data['data'])

#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_company')
#     def test_get_tree_detailed_statistics(self,mock_get_user_company):
#         """Test detailed tree includes statistics"""
#         mock_get_user_company.return_value = self.mock_get_user_company
#         response = self.client.get(f'{self.base_url}get-tree-detailed/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         stats = response.data['data']['statistics']
#         self.assertIn('total_accounts', stats)
#         self.assertIn('active_accounts', stats)
#         self.assertIn('header_accounts', stats)
#         self.assertIn('accounts_by_type', stats)
#         self.assertGreaterEqual(stats['total_accounts'], 2)

#     def test_get_tree_detailed_unauthorized(self):
#         """Test get detailed tree without authentication"""
#         self.logout()
#         response = self.client.get(f'{self.base_url}get-tree-detailed/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     #GET location entities
#     @patch('accounting.configuration.utility_funcs.fiscal_period_funcs.AccountingUtils.get_user_location')
#     def test_get_location_entities(self,mock_get_user_location):
#         mock_get_user_location.return_value = self.mock_get_user_location
#         response = self.client.get(f"{self.base_url}get-entity/?entity_type=LOCATION")
        
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(len(response.data['data']),2)

        