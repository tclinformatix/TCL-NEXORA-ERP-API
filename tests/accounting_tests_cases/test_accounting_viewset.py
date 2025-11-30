# from rest_framework import status
# from tests.db.base import TestBaseDatabase
# from accounting.models import Account, CompanyAccountingConfig, Currency
# from snapshot.models import CompanyModelSnapShot
# from unittest.mock import patch


# class TestAccountViewset(TestBaseDatabase):

#     def setUp(self):
#         super().setUp()
#         self.base_url = '/api/accounting/account/'
        
#         # Patch UserHandler methods - use the correct import path
#         self.user_handler_patcher = patch('authentication.user_handler.UserHandler.get_HRM_user_company')
#         self.mock_get_company = self.user_handler_patcher.start()
#         self.mock_get_company.return_value = self.company_01
        
#         # Also patch is_HRM_USER to return True
#         self.is_hrm_patcher = patch('authentication.user_handler.UserHandler.is_HRM_USER')
#         self.mock_is_hrm = self.is_hrm_patcher.start()
#         self.mock_is_hrm.return_value = True
        
#         # Create currency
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
#             account_type='ASSET',
#             normal_balance='DEBIT',
#             is_header=True,
#             created_by_user_type='CLI',
#             updated_by_user_type='CLI'
#         )
        
#         self.child_account = Account.objects.create(
#             company=self.company_01,
#             name='Cash',
#             account_type='ASSET',
#             normal_balance='DEBIT',
#             parent=self.asset_account,
#             created_by_user_type='CLI',
#             updated_by_user_type='CLI'
#         )
    
#     def tearDown(self):
#         """Stop the patchers"""
#         self.user_handler_patcher.stop()
#         self.is_hrm_patcher.stop()
#         super().tearDown()

#     # GET ACCOUNTS TESTS
#     def test_get_accounts_success(self):
#         """Test successful retrieval of all accounts"""
#         response = self.client.get(f'{self.base_url}get-accounts/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIsInstance(response.data, list)
#         self.assertGreaterEqual(len(response.data), 2)

#     def test_get_accounts_unauthorized(self):
#         """Test get accounts without authentication"""
#         self.client.credentials()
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
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-account/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # CREATE ACCOUNT TESTS
#     def test_create_account_success(self):
#         """Test successful account creation"""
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

#     def test_create_account_with_parent(self):
#         """Test creating account with parent"""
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

#     def test_create_account_missing_required_fields(self):
#         """Test create account with missing required fields"""
#         data = {'account_type': 'ASSET'}
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_create_account_invalid_type(self):
#         """Test create account with invalid account type"""
#         data = {
#             'name': 'Invalid Account',
#             'account_type': 'INVALID_TYPE',
#             'normal_balance': 'DEBIT'
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_create_account_duplicate_code(self):
#         """Test create account with duplicate code"""
#         data = {
#             'name': 'Duplicate Code Account',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT',
#             'code': self.asset_account.code
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_create_account_unauthorized(self):
#         """Test create account without authentication"""
#         self.client.credentials()
#         data = {
#             'name': 'Test',
#             'account_type': 'ASSET',
#             'normal_balance': 'DEBIT'
#         }
#         response = self.client.post(f'{self.base_url}create-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # UPDATE ACCOUNT TESTS
#     def test_update_account_success(self):
#         """Test successful account update"""
#         data = {'name': 'Updated Assets'}
#         response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['name'], 'Updated Assets')

#     def test_update_account_partial(self):
#         """Test partial update of account"""
#         data = {'description': 'New description'}
#         response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['description'], 'New description')

#     def test_update_account_not_found(self):
#         """Test update non-existent account"""
#         data = {'name': 'Updated'}
#         response = self.client.put(f'{self.base_url}99999/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_update_account_unauthorized(self):
#         """Test update account without authentication"""
#         self.client.credentials()
#         data = {'name': 'Updated'}
#         response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # DELETE ACCOUNT TESTS
#     def test_delete_account_success(self):
#         """Test successful account deletion"""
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

#     def test_delete_account_with_children(self):
#         """Test delete account that has children"""
#         response = self.client.delete(f'{self.base_url}{self.asset_account.id}/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
#         self.assertTrue(Account.objects.filter(id=self.asset_account.id).exists())

#     def test_delete_account_not_found(self):
#         """Test delete non-existent account"""
#         response = self.client.delete(f'{self.base_url}99999/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

#     def test_delete_account_unauthorized(self):
#         """Test delete account without authentication"""
#         self.client.credentials()
#         response = self.client.delete(f'{self.base_url}{self.child_account.id}/delete-account/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET HIERARCHY TESTS
#     def test_get_hierarchy_success(self):
#         """Test successful hierarchy retrieval"""
#         response = self.client.get(f'{self.base_url}{self.child_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('full_path', response.data)
#         self.assertIn('level', response.data)
#         self.assertIn('Assets', response.data['full_path'])

#     def test_get_hierarchy_root_account(self):
#         """Test hierarchy for root account"""
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['level'], 0)

#     def test_get_hierarchy_not_found(self):
#         """Test hierarchy for non-existent account"""
#         response = self.client.get(f'{self.base_url}99999/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_get_hierarchy_unauthorized(self):
#         """Test get hierarchy without authentication"""
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET DESCENDANTS TESTS
#     def test_get_descendants_success(self):
#         """Test successful descendants retrieval"""
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('descendants', response.data)
#         self.assertIn('total_descendants', response.data)
#         self.assertGreaterEqual(response.data['total_descendants'], 1)

#     def test_get_descendants_no_children(self):
#         """Test descendants for account with no children"""
#         response = self.client.get(f'{self.base_url}{self.child_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertEqual(response.data['total_descendants'], 0)

#     def test_get_descendants_not_found(self):
#         """Test descendants for non-existent account"""
#         response = self.client.get(f'{self.base_url}99999/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

#     def test_get_descendants_unauthorized(self):
#         """Test get descendants without authentication"""
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET TREE TESTS
#     def test_get_tree_success(self):
#         """Test successful tree retrieval"""
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('tree', response.data)
#         self.assertIsInstance(response.data['tree'], list)

#     def test_get_tree_structure(self):
#         """Test tree structure contains children"""
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         tree = response.data['tree']
#         has_children = any(len(node.get('children', [])) > 0 for node in tree)
#         self.assertTrue(has_children, "Tree should contain at least one account with children")

#     def test_get_tree_unauthorized(self):
#         """Test get tree without authentication"""
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}get-tree/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

#     # GET DETAILED TREE TESTS
#     def test_get_tree_detailed_success(self):
#         """Test successful detailed tree retrieval"""
#         response = self.client.get(f'{self.base_url}get-tree-detailed/')
#         self.assertEqual(response.status_code, status.HTTP_200_OK)
#         self.assertIn('data', response.data)
#         self.assertIn('company', response.data['data'])
#         self.assertIn('statistics', response.data['data'])
#         self.assertIn('tree', response.data['data'])

#     def test_get_tree_detailed_statistics(self):
#         """Test detailed tree includes statistics"""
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
#         self.client.credentials()
#         response = self.client.get(f'{self.base_url}get-tree-detailed/')
#         self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)