from rest_framework.test import APITestCase
from rest_framework import status
from django.urls import reverse
from unittest.mock import patch
from datetime import date

from accounting.models import FiscalYear, FiscalPeriod, Account
from snapshot.models import CompanyModelSnapShot
from inventory_management.models import ItemCategory, ItemSubCategory


class TestBaseDatabase(APITestCase):
    """Base test class with common setup"""

    def setUp(self):
        super().setUp()
        
        # ====================================================================
        # MOCK 1: HRM Permission Client (prevents HTTP requests to HRM)
        # ====================================================================
        self.permission_client_patcher = patch(
            'permission_manager.client.HRMPermissionClient.check_user_permission'
        )
        self.mock_check_permission = self.permission_client_patcher.start()
        self.mock_check_permission.return_value = True  # Allow all by default
        
        # ====================================================================
        # MOCK 2: HRM Authentication
        # ====================================================================
        self.patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate_token = self.patcher.start()
        
        # ====================================================================
        # Create Test Companies
        # ====================================================================
        self.company_01 = CompanyModelSnapShot.objects.create(
            reference_id="1",
            company_name="Tanvir Constructions Ltd",
        )
        
        self.company_02 = CompanyModelSnapShot.objects.create(
            reference_id="2",
            company_name="ABC Industries Ltd",
        )

        self.company_03 = CompanyModelSnapShot.objects.create(
            reference_id="3",
            company_name="XYZ Industries Ltd",
        )
        
        # ====================================================================
        # Create Test Fiscal Years
        # ====================================================================
        self.fiscal_year_01 = FiscalYear.objects.create(
            company=self.company_01,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 12, 31),
            is_active=True,
            is_closed=False
        )
        
        self.fiscal_year_02 = FiscalYear.objects.create(
            company=self.company_01,
            start_date=date(2023, 1, 1),
            end_date=date(2023, 12, 31),
            is_active=False,
            is_closed=True
        )
        
        self.fiscal_year_03 = FiscalYear.objects.create(
            company=self.company_02,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            is_active=True,
            is_closed=False
        )

        self.fiscal_period_01 = FiscalPeriod.objects.create(
            fiscal_year=self.fiscal_year_01,
            name='Test Fiscal Period 01',
            start_date="2024-09-01",
            end_date="2024-10-31",
            status="OPEN"
        )
        
        # ====================================================================
        # Mock User Data
        # ====================================================================
        self.mock_user_data = {
            'user_id': 123,
            'username': '123',
            'email': '213@example.com',
            'company_id': 1,
            'company_name': 'Tanvir Constructions Ltd',
        }

        self.mock_get_user_company = (
            self.company_01, 
            [self.company_01, self.company_02]
        )
        
        self.mock_validate_token.return_value = self.mock_user_data
        
        self.test_token = "test_jwt_token_123"
        self.authenticate()
    
    def authenticate(self):
        """Add authentication header to client"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.test_token}')

    def logout(self):
        self.client.credentials()
    
    def tearDown(self):
        """Clean up - stop all patchers"""
        self.permission_client_patcher.stop()
        self.patcher.stop()
        self.client.credentials()
        super().tearDown()
    
    # ========================================================================
    # HELPER METHOD: Create test accounts with all required fields
    # ========================================================================
    
    def create_test_account(self, company, name, code, account_type, normal_balance="debit"):
        """
        Helper method to create test accounts with all required fields
        
        Args:
            company: Company object
            name: Account name
            code: Account code
            account_type: 'asset', 'liability', 'equity', 'revenue', 'expense'
            normal_balance: 'debit' or 'credit'
        """
        return Account.objects.create(
            company=company,
            name=name,
            code=code,
            account_type=account_type,
            normal_balance=normal_balance,
            created_by_user_type="CLI",
            updated_by_user_type="CLI"
        )


class ItemCategoryTestCase(TestBaseDatabase):
    """Test cases for Item Category operations"""

    def setUp(self):
        super().setUp()
        
        # ====================================================================
        # Create Test Accounts with ALL required fields
        # ====================================================================
        
        # Inventory Account (Asset, Debit)
        self.inventory_account = self.create_test_account(
            company=self.company_01,
            name="Inventory Asset",
            code="1400",
            account_type="ASSET",
            normal_balance="DEBIT"
        )
        
        # Cost of Goods Sold Account (Expense, Debit)
        self.cogs_account = self.create_test_account(
            company=self.company_01,
            name="Cost of Goods Sold",
            code="5000",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        # Inventory Adjustment Account (Expense, Debit)
        self.adjustment_account = self.create_test_account(
            company=self.company_01,
            name="Inventory Adjustment",
            code="5100",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        # Accounts for company_02 (for testing company isolation)
        self.inventory_account_c2 = self.create_test_account(
            company=self.company_02,
            name="Inventory Asset C2",
            code="1400",
            account_type="ASSET",
            normal_balance="DEBIT"
        )
        
        self.cogs_account_c2 = self.create_test_account(
            company=self.company_02,
            name="COGS C2",
            code="5000",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        self.adjustment_account_c2 = self.create_test_account(
            company=self.company_02,
            name="Adjustment C2",
            code="5100",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        # ====================================================================
        # Create Test Categories
        # ====================================================================
        
        # Category 1: Raw Materials (company_01)
        self.category_raw_materials = ItemCategory.objects.create(
            company=self.company_01,
            code="RAW-MAT",
            name="Raw Materials",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True,
            category_priority=100
        )
        
        # Category 2: Finished Goods (company_01)
        self.category_finished_goods = ItemCategory.objects.create(
            company=self.company_01,
            code="FIN-GOODS",
            name="Finished Goods",
            valuation_method="FIFO",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True,
            category_priority=90
        )
        
        # Category 3: With parent (company_01)
        self.category_child = ItemCategory.objects.create(
            company=self.company_01,
            code="CHILD-CAT",
            name="Child Category",
            parent=self.category_raw_materials,
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True,
            category_priority=80
        )
        
        # Category 4: Inactive category (company_01)
        self.category_inactive = ItemCategory.objects.create(
            company=self.company_01,
            code="INACTIVE",
            name="Inactive Category",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=False,
            category_priority=70
        )
        
        # Category 5: Different company (company_02)
        self.category_company2 = ItemCategory.objects.create(
            company=self.company_02,
            code="COMPANY2-CAT",
            name="Company 2 Category",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account_c2,
            cogs_account=self.cogs_account_c2,
            adjustment_account=self.adjustment_account_c2,
            is_active=True,
            category_priority=100
        )
        
        # ====================================================================
        # Mock Company Context
        # ====================================================================
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_company = self.company_patcher.start()
        self.mock_company.return_value = self.mock_get_user_company

    def tearDown(self):
        self.company_patcher.stop()
        super().tearDown()

    # ========================================================================
    # LIST/FETCH TESTS
    # ========================================================================

    def test_fetch_categories_success(self):
        """Test fetching all categories for authenticated user's company"""
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should return 4 categories for company_01 (3 active + 1 inactive)
        self.assertEqual(len(response.data), 4)
        
        # Verify company isolation - should not include company_02's category
        codes = [cat['code'] for cat in response.data]
        self.assertIn('RAW-MAT', codes)
        self.assertIn('FIN-GOODS', codes)
        self.assertNotIn('COMPANY2-CAT', codes)

    def test_fetch_categories_with_search(self):
        """Test searching categories by name or code"""
        url = reverse('inventory_management:item-category-fetch-categories')
        
        # Search by name
        response = self.client.get(url, {'search': 'Raw'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Raw Materials')
        
        # Search by code
        response = self.client.get(url, {'search': 'FIN-GOODS'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['code'], 'FIN-GOODS')

    def test_fetch_categories_filter_by_parent(self):
        """Test filtering categories by parent"""
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url, {'parent_id': str(self.category_raw_materials.id)})
        print(f"Response: {response.data}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['code'], 'CHILD-CAT')

    def test_fetch_categories_filter_by_valuation_method(self):
        """Test filtering categories by valuation method"""
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url, {'valuation_method': 'FIFO'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['code'], 'FIN-GOODS')

    def test_fetch_categories_filter_by_is_active(self):
        """Test filtering categories by active status"""
        url = reverse('inventory_management:item-category-fetch-categories')
        
        # Filter active only
        response = self.client.get(url, {'is_active': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 3)  # 3 active categories
        
        # Filter inactive only
        response = self.client.get(url, {'is_active': 'false'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)  # 1 inactive category

    def test_fetch_categories_unauthenticated(self):
        """Test that unauthenticated requests are rejected"""
        self.logout()
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # ========================================================================
    # CREATE TESTS
    # ========================================================================

    def test_create_category_success(self):
        """Test creating a new category successfully"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'TOOLS',
            'name': 'Tools & Equipment',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id),
            'is_active': True,
            'category_priority': 80
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['code'], 'TOOLS')
        self.assertEqual(response.data['name'], 'Tools & Equipment')
        self.assertEqual(response.data['valuation_method'], 'WEIGHTED_AVG')
        
        # Verify in database
        category = ItemCategory.objects.get(id=response.data['id'])
        self.assertEqual(category.company, self.company_01)

    def test_create_category_with_parent(self):
        """Test creating a category with a parent"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'SUB-RAW',
            'name': 'Sub Raw Materials',
            'parent': str(self.category_raw_materials.id),
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['parent'], self.category_raw_materials.id)

    def test_create_category_auto_uppercase_code(self):
        """Test that category codes are automatically uppercased"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'lowercase-code',
            'name': 'Test Category',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['code'], 'LOWERCASE-CODE')

    def test_create_category_duplicate_code(self):
        """Test that duplicate category codes are rejected (globally unique)"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'RAW-MAT',  # Already exists
            'name': 'Another Raw Materials',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    def test_create_category_parent_different_company(self):
        """Test that parent must be from same company"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'TEST-CAT',
            'name': 'Test Category',
            'parent': str(self.category_company2.id),  # Different company
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_category_accounts_different_company(self):
        """Test that accounts must be from same company"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'TEST-CAT',
            'name': 'Test Category',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account_c2.id),  # Different company
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_category_missing_required_fields(self):
        """Test creating category with missing required fields"""
        url = reverse('inventory_management:item-category-create-category')
        
        # Missing code
        response = self.client.post(url, {'name': 'Test'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Missing name
        response = self.client.post(url, {'code': 'TEST'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ========================================================================
    # UPDATE TESTS
    # ========================================================================

    def test_update_category_success(self):
        """Test updating a category successfully"""
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': self.category_raw_materials.id})
        data = {
            'code': 'RAW-MAT',
            'name': 'Updated Raw Materials',
            'valuation_method': 'FIFO',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id),
            'category_priority': 110
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Updated Raw Materials')
        self.assertEqual(response.data['data']['valuation_method'], 'FIFO')
        
        # Verify in database
        self.category_raw_materials.refresh_from_db()
        self.assertEqual(self.category_raw_materials.name, 'Updated Raw Materials')

    def test_partial_update_category(self):
        """Test partial update (PATCH) of category"""
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': self.category_raw_materials.id})
        data = {'name': 'Partially Updated'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Partially Updated')
        # Other fields should remain unchanged
        self.assertEqual(response.data['data']['code'], 'RAW-MAT')

    def test_update_category_change_parent(self):
        """Test changing category parent"""
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': self.category_child.id})
        data = {
            'code': 'CHILD-CAT',
            'name': 'Child Category',
            'parent': str(self.category_finished_goods.id),  # Change parent
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify parent changed
        self.category_child.refresh_from_db()
        self.assertEqual(self.category_child.parent, self.category_finished_goods)

    def test_update_category_self_parent(self):
        """Test that category cannot be its own parent"""
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': self.category_raw_materials.id})
        data = {
            'code': 'RAW-MAT',
            'name': 'Raw Materials',
            'parent': str(self.category_raw_materials.id),  # Self as parent
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_category_circular_reference(self):
        """Test that circular parent references are prevented"""
        # Create hierarchy: A -> B -> C
        # Then try to make A's parent = C (circular)
        
        category_a = ItemCategory.objects.create(
            company=self.company_01,
            code="CAT-A",
            name="Category A",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account
        )
        
        category_b = ItemCategory.objects.create(
            company=self.company_01,
            code="CAT-B",
            name="Category B",
            parent=category_a,
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account
        )
        
        category_c = ItemCategory.objects.create(
            company=self.company_01,
            code="CAT-C",
            name="Category C",
            parent=category_b,
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account
        )
        
        # Try to make A's parent = C (circular)
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': category_a.id})
        data = {
            'code': 'CAT-A',
            'name': 'Category A',
            'parent': str(category_c.id),  # Circular!
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_category_different_company(self):
        """Test that users cannot update categories from other companies"""
        url = reverse('inventory_management:item-category-update-category', 
                     kwargs={'pk': self.category_company2.id})
        data = {
            'code': 'COMPANY2-CAT',
            'name': 'Updated Name',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account_c2.id),
            'cogs_account': str(self.cogs_account_c2.id),
            'adjustment_account': str(self.adjustment_account_c2.id)
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ========================================================================
    # DELETE TESTS
    # ========================================================================

    def test_delete_category_success(self):
        """Test deleting an unused category successfully"""
        # Create a new category with no children or items
        category_to_delete = ItemCategory.objects.create(
            company=self.company_01,
            code="TO-DELETE",
            name="To Delete",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account
        )
        
        url = reverse('inventory_management:item-category-delete-category', 
                     kwargs={'pk': category_to_delete.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify deletion
        self.assertFalse(ItemCategory.objects.filter(id=category_to_delete.id).exists())

    def test_delete_category_with_subcategories(self):
        """Test that categories with subcategories cannot be deleted"""
        url = reverse('inventory_management:item-category-delete-category', 
                     kwargs={'pk': self.category_raw_materials.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    def test_delete_category_with_children(self):
        """Test that categories with child items cannot be deleted"""
        # Create a subcategory with an item
        from inventory_management.models import ItemSubCategory, Item, UnitOfMeasure
        
        subcategory = ItemSubCategory.objects.create(
            category=self.category_finished_goods,
            name="Test Subcategory"
        )
        
        # Create UOM for item
        uom = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Piece",
            symbol="PC"
        )
        
        # Create item
        Item.objects.create(
            company=self.company_01,
            sku="TEST-001",
            sub_category=subcategory,
            name="Test Item",
            base_uom=uom,
            purchase_uom=uom,
            sale_uom=uom,
            is_stock_item=True
        )
        
        url = reverse('inventory_management:item-category-delete-category', 
                     kwargs={'pk': self.category_finished_goods.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_category_different_company(self):
        """Test that users cannot delete categories from other companies"""
        url = reverse('inventory_management:item-category-delete-category', 
                     kwargs={'pk': self.category_company2.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ========================================================================
    # TOGGLE STATUS TESTS
    # ========================================================================

    def test_toggle_status_activate(self):
        """Test activating an inactive category"""
        url = reverse('inventory_management:item-category-toggle-status', 
                     kwargs={'pk': self.category_inactive.id})
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        self.category_inactive.refresh_from_db()
        self.assertTrue(self.category_inactive.is_active)

    def test_toggle_status_deactivate(self):
        """Test deactivating an active category"""
        url = reverse('inventory_management:item-category-toggle-status', 
                     kwargs={'pk': self.category_raw_materials.id})
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        self.category_raw_materials.refresh_from_db()
        self.assertFalse(self.category_raw_materials.is_active)

    # ========================================================================
    # EDGE CASE TESTS
    # ========================================================================

    def test_category_ordering_by_priority(self):
        """Test that categories are ordered by priority (desc)"""
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # First category should have highest priority
        priorities = [cat['category_priority'] for cat in response.data]
        self.assertEqual(priorities, sorted(priorities, reverse=True))

    def test_category_default_values(self):
        """Test that default values are set correctly"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'DEFAULT-TEST',
            'name': 'Default Test',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
            # Not providing is_active or category_priority
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['is_active'])  # Default True
        self.assertIsNotNone(response.data.get('category_priority'))

    def test_category_code_max_length(self):
        """Test category code maximum length validation"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'A' * 100,  # Max length
            'name': 'Test Category',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_category_code_exceeds_max_length(self):
        """Test category code exceeding maximum length"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'A' * 101,  # Exceeds max length
            'name': 'Test Category',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ========================================================================
    # COMPANY ISOLATION TESTS
    # ========================================================================

    def test_company_isolation_list(self):
        """Test that categories are properly isolated by company"""
        url = reverse('inventory_management:item-category-fetch-categories')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify all returned categories belong to company_01
        for category in response.data:
            self.assertEqual(category['company'], self.company_01.id)

    def test_company_isolation_create(self):
        """Test that categories are automatically created for user's company"""
        url = reverse('inventory_management:item-category-create-category')
        data = {
            'code': 'ISO-TEST',
            'name': 'Isolation Test',
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': str(self.inventory_account.id),
            'cogs_account': str(self.cogs_account.id),
            'adjustment_account': str(self.adjustment_account.id)
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Verify created for company_01
        category = ItemCategory.objects.get(id=response.data['id'])
        self.assertEqual(category.company, self.company_01)