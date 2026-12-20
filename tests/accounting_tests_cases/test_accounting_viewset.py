from rest_framework import status
from tests.db.base import TestBaseDatabase
from unittest.mock import patch
from accounting.models import Account,Currency,CompanyAccountingConfig


class TestAccountViewset(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url = '/api/accounting/account/'      

        self.currency = Currency.objects.create(
            company=self.company_01,
            code='BDT',
            name='Bangladeshi Taka',
            symbol='৳',
            precision=2
        )
        
        # Create accounting config
        self.config = CompanyAccountingConfig.objects.create(
            company=self.company_01,
            currency=self.currency,
            code_format='HIERARCHICAL',
            spacing_strategy='INTELLIGENT',
            max_hierarchy_depth=5,
            enforce_parent_type_match=False
        )
        
        # Create sample accounts
        self.asset_account = Account.objects.create(
            company=self.company_01,
            name='Assets',
            code='1000',
            account_type='ASSET',
            normal_balance='DEBIT',
            is_header=True,
            created_by_user_type='CLI',
            updated_by_user_type='CLI'
        )
        
        self.child_account = Account.objects.create(
            company=self.company_01,
            name='Cash',
            code='1100',
            account_type='ASSET',
            normal_balance='DEBIT',
            parent=self.asset_account,
            created_by_user_type='CLI',
            updated_by_user_type='CLI'
        )
        
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_accounts_success(self,mock_get_user_company):
        """Test successful retrieval of all accounts"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}get-accounts/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, dict)
        self.assertGreaterEqual(len(response.data), 2)

    def test_get_accounts_unauthorized(self):
        """Test get accounts without authentication"""
        self.logout()
        response = self.client.get(f'{self.base_url}get-accounts/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # GET SINGLE ACCOUNT TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_account_success(self, mock_get_user_company):
        """Test successful retrieval of single account"""
        # Lookups are scoped to the caller's companies.
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-account/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.asset_account.id)
        self.assertEqual(response.data['name'], 'Assets')

    def test_get_account_not_found(self):
        """Test get account with invalid ID"""
        response = self.client.get(f'{self.base_url}99999/get-account/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_account_unauthorized(self):
        """Test get account without authentication"""
        self.logout()
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-account/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # CREATE ACCOUNT TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_create_account_success(self,mock_get_user_company):
        """Test successful account creation"""
        mock_get_user_company.return_value = self.mock_get_user_company
        data = {
            'name': 'Bank Account',
            'account_type': 'ASSET',
            'normal_balance': 'DEBIT',
            'description': 'Bank accounts',
            'is_active': True,
            'is_header': False
        }
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Bank Account')
        self.assertTrue(Account.objects.filter(name='Bank Account').exists())
    
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_create_account_with_parent(self,mock_get_user_company):
        """Test creating account with parent"""
        mock_get_user_company.return_value = self.mock_get_user_company
        data = {
            'name': 'Petty Cash',
            'account_type': 'ASSET',
            'normal_balance': 'DEBIT',
            'parent': self.asset_account.id,
            'is_active': True,
            'is_header': False
        }
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['parent'], self.asset_account.id)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_create_account_missing_required_fields(self,mock_get_user_company):
        """Test create account with missing required fields"""
        mock_get_user_company.return_value = self.mock_get_user_company
        data = {'account_type': 'ASSET'}
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_create_account_invalid_type(self,mock_get_user_company):
        """Test create account with invalid account type"""
        mock_get_user_company.return_value = self.mock_get_user_company
        data = {
            'name': 'Invalid Account',
            'account_type': 'INVALID_TYPE',
            'normal_balance': 'DEBIT'
        }
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_create_account_duplicate_code(self,mock_get_user_company):
        """Test create account with duplicate code"""
        mock_get_user_company.return_value= self.mock_get_user_company
        data = {
            'name': 'Duplicate Code Account',
            'account_type': 'ASSET',
            'normal_balance': 'DEBIT',
            'code': self.asset_account.code,
            'is_active': True,
            'is_header': True
        }
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        
        # Print the actual error to debug
        if response.status_code == 500:
            print(f"Error details: {response.data}")
            print(f"Expected 400, got 500")
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_account_unauthorized(self):
        """Test create account without authentication"""
        self.logout()
        data = {
            'name': 'Test',
            'account_type': 'ASSET',
            'normal_balance': 'DEBIT'
        }
        response = self.client.post(f'{self.base_url}create-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # UPDATE ACCOUNT TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_update_account_success(self,mock_get_user_company):
        """Test successful account update"""
        mock_get_user_company.return_value = self.mock_get_user_company
        data = {'name': 'Updated Assets'}
        response = self.client.put(f'{self.base_url}{self.asset_account.id}/update-account/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated Assets')

    #DELETE ACCOUNT TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_delete_account_success(self,mock_get_user_company):
        """Test successful account deletion"""
        mock_get_user_company.return_value = self.mock_get_user_company
        account = Account.objects.create(
            company=self.company_01,
            name='To Delete',
            account_type='EXPENSE',
            normal_balance='DEBIT',
            created_by_user_type='CLI',
            updated_by_user_type='CLI'
        )
        response = self.client.delete(f'{self.base_url}{account.id}/delete-account/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Account.objects.filter(id=account.id).exists())

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_delete_account_with_children(self,mock_get_user_company):
        """Test delete account that has children"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.delete(f'{self.base_url}{self.asset_account.id}/delete-account/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(Account.objects.filter(id=self.asset_account.id).exists())

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_delete_account_not_found(self,mock_get_user_company):
        """Test delete non-existent account"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.delete(f'{self.base_url}99999/delete-account/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_delete_account_unauthorized(self,mock_get_user_company):
        """Test delete account without authentication"""
        self.logout()
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.delete(f'{self.base_url}{self.child_account.id}/delete-account/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # MULTI-COMPANY TESTS
    def _post_account(self, company):
        return self.client.post(f'{self.base_url}create-account/', {
            # Same shape as the chart of accounts page sends
            'code': '',
            'name': 'Other Company Account',
            'account_type': 'ASSET',
            'normal_balance': 'DEBIT',
            'parent': '',
            'description': '',
            'is_active': True,
            'company': str(company.id),
        }, format='json')

    def _configure_company_02(self):
        CompanyAccountingConfig.objects.create(
            company=self.company_02,
            currency=Currency.objects.create(
                company=self.company_02, code='BDT', name='Taka', symbol='৳', precision=2
            ),
            code_format='HIERARCHICAL',
            spacing_strategy='INTELLIGENT',
            max_hierarchy_depth=5,
            enforce_parent_type_match=False
        )

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_account_lifecycle_in_selected_company(self, mock_get_user_company):
        """Create, edit and delete work in an allowed company other than the user's own"""
        self._configure_company_02()
        # A super user has no own company (None)
        for own_company in (self.company_01, None):
            with self.subTest(own_company=own_company):
                mock_get_user_company.return_value = (own_company, [self.company_01, self.company_02])
                response = self._post_account(self.company_02)
                self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
                account = Account.objects.get(name='Other Company Account')
                self.assertEqual(account.company, self.company_02)

                response = self.client.put(
                    f'{self.base_url}{account.id}/update-account/', {'name': 'Renamed'}, format='json'
                )
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
                response = self.client.delete(f'{self.base_url}{account.id}/delete-account/')
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_account_in_inaccessible_company_rejected(self, mock_get_user_company):
        """A company outside the user's access cannot be created in, edited or deleted from"""
        self._configure_company_02()
        mock_get_user_company.return_value = (self.company_01, [self.company_01])
        response = self._post_account(self.company_02)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Account.objects.filter(name='Other Company Account').exists())

        account = Account.objects.create(
            company=self.company_02, name='Foreign', account_type='ASSET', normal_balance='DEBIT',
            created_by_user_type='CLI', updated_by_user_type='CLI'
        )
        url = f'{self.base_url}{account.id}'
        self.assertEqual(
            self.client.put(f'{url}/update-account/', {'name': 'X'}, format='json').status_code,
            status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(
            self.client.delete(f'{url}/delete-account/').status_code, status.HTTP_400_BAD_REQUEST
        )

    # GET HIERARCHY TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_hierarchy_success(self,mock_get_user_company):
        """Test successful hierarchy retrieval"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}{self.child_account.id}/get-hierarchy/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('full_path', response.data)
        self.assertIn('level', response.data)
        self.assertIn('Assets', response.data['full_path'])

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_hierarchy_root_account(self,mock_get_user_company):
        """Test hierarchy for root account"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['level'], 0)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_hierarchy_not_found(self,mock_get_user_company):
        """Test hierarchy for non-existent account"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}99999/get-hierarchy/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_hierarchy_unauthorized(self,mock_get_user_company):
        """Test get hierarchy without authentication"""
        mock_get_user_company.return_value = self.mock_get_user_company
        self.client.credentials()
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-hierarchy/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # GET DESCENDANTS TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_descendants_success(self,mock_get_user_company):
        """Test successful descendants retrieval"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('descendants', response.data)
        self.assertIn('total_descendants', response.data)
        self.assertGreaterEqual(response.data['total_descendants'], 1)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_descendants_no_children(self,mock_get_user_company):
        """Test descendants for account with no children"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}{self.child_account.id}/get-descendants/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_descendants'], 0)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_descendants_not_found(self,mock_get_user_company):
        """Test descendants for non-existent account"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}99999/get-descendants/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_descendants_unauthorized(self):
        """Test get descendants without authentication"""
        self.logout()
        response = self.client.get(f'{self.base_url}{self.asset_account.id}/get-descendants/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # GET TREE TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_tree_success(self,mock_get_user_company):
        """Test successful tree retrieval"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}get-tree/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('tree', response.data)
        self.assertIsInstance(response.data['tree'], list)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_tree_structure(self,mock_get_user_company):
        """Test tree structure contains children"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}get-tree/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        tree = response.data['tree']
        has_children = any(len(node.get('children', [])) > 0 for node in tree)
        self.assertTrue(has_children, "Tree should contain at least one account with children")

    def test_get_tree_unauthorized(self):
        """Test get tree without authentication"""
        self.logout()
        response = self.client.get(f'{self.base_url}get-tree/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # GET DETAILED TREE TESTS
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_tree_detailed_success(self,mock_get_user_company):
        """Test successful detailed tree retrieval"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}get-tree-detailed/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('data', response.data)
        self.assertIn('company', response.data['data'])
        self.assertIn('statistics', response.data['data'])
        self.assertIn('tree', response.data['data'])

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_get_tree_detailed_statistics(self,mock_get_user_company):
        """Test detailed tree includes statistics"""
        mock_get_user_company.return_value = self.mock_get_user_company
        response = self.client.get(f'{self.base_url}get-tree-detailed/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        stats = response.data['data']['statistics']
        self.assertIn('total_accounts', stats)
        self.assertIn('active_accounts', stats)
        self.assertIn('header_accounts', stats)
        self.assertIn('accounts_by_type', stats)
        self.assertGreaterEqual(stats['total_accounts'], 2)

    def test_get_tree_detailed_unauthorized(self):
        """Test get detailed tree without authentication"""
        self.logout()
        response = self.client.get(f'{self.base_url}get-tree-detailed/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    #GET location entities
    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location')
    def test_get_location_entities(self,mock_get_user_location):
        mock_get_user_location.return_value = self.mock_get_user_location
        response = self.client.get(f"{self.base_url}get-entity/", {'entity_type': 'LOCATION/BRANCH'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']),2)

    def test_get_entities_requires_entity_type(self):
        response = self.client.get(f"{self.base_url}get-entity/")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        