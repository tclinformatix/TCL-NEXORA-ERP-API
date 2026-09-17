from rest_framework.test import APITestCase
from rest_framework import status
from django.urls import reverse
from unittest.mock import patch
from datetime import date

from accounting.models import FiscalYear, FiscalPeriod, Account
from snapshot.models import CompanyModelSnapShot
from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item
)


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
        self.addCleanup(self.permission_client_patcher.stop)
        self.mock_check_permission.return_value = True
        
        # ====================================================================
        # MOCK 2: HRM Authentication
        # ====================================================================
        self.patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate_token = self.patcher.start()
        self.addCleanup(self.patcher.stop)
        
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
        self.client.credentials()
        super().tearDown()
    
    # ========================================================================
    # HELPER METHOD: Create test accounts with all required fields
    # ========================================================================
    
    def create_test_account(self, company, name, code, account_type, normal_balance="DEBIT"):
        """Helper method to create test accounts with all required fields"""
        return Account.objects.create(
            company=company,
            name=name,
            code=code,
            account_type=account_type,
            normal_balance=normal_balance,
            created_by_user_type="CLI",
            updated_by_user_type="CLI"
        )


class ItemOperationsTestCase(TestBaseDatabase):
    """Test cases for Item SubCategory and Item operations"""

    def setUp(self):
        super().setUp()
        
        # ====================================================================
        # Create Test Accounts
        # ====================================================================
        self.inventory_account = self.create_test_account(
            company=self.company_01,
            name="Inventory ASSET",
            code="1400",
            account_type="ASSET",
            normal_balance="DEBIT"
        )
        
        self.cogs_account = self.create_test_account(
            company=self.company_01,
            name="Cost of Goods Sold",
            code="5000",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        self.adjustment_account = self.create_test_account(
            company=self.company_01,
            name="Inventory Adjustment",
            code="5100",
            account_type="EXPENSE",
            normal_balance="DEBIT"
        )
        
        # Accounts for company_02
        self.inventory_account_c2 = self.create_test_account(
            company=self.company_02,
            name="Inventory C2",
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
        # Create Test UOMs
        # ====================================================================
        self.uom_kg = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Kilogram",
            symbol="KG"
        )
        
        self.uom_piece = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Piece",
            symbol="PC"
        )
        
        self.uom_liter = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Liter",
            symbol="L"
        )
        
        # UOM for company_02
        self.uom_box_c2 = UnitOfMeasure.objects.create(
            company=self.company_02,
            name="Box",
            symbol="BOX"
        )
        
        # ====================================================================
        # Create Test Categories
        # ====================================================================
        self.category_raw = ItemCategory.objects.create(
            company=self.company_01,
            code="RAW-MAT",
            name="Raw Materials",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True
        )
        
        self.category_finished = ItemCategory.objects.create(
            company=self.company_01,
            code="FIN-GOODS",
            name="Finished Goods",
            valuation_method="FIFO",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True
        )
        
        # Category for company_02
        self.category_c2 = ItemCategory.objects.create(
            company=self.company_02,
            code="CAT-C2",
            name="Category C2",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account_c2,
            cogs_account=self.cogs_account_c2,
            adjustment_account=self.adjustment_account_c2,
            is_active=True
        )
        
        # ====================================================================
        # Create Test SubCategories
        # ====================================================================
        self.subcat_steel = ItemSubCategory.objects.create(
            category=self.category_raw,
            name="Steel Products"
        )
        
        self.subcat_cement = ItemSubCategory.objects.create(
            category=self.category_raw,
            name="Cement"
        )
        
        self.subcat_tools = ItemSubCategory.objects.create(
            category=self.category_finished,
            name="Tools"
        )
        
        # SubCategory for company_02
        self.subcat_c2 = ItemSubCategory.objects.create(
            category=self.category_c2,
            name="SubCat C2"
        )
        
        # ====================================================================
        # Create Test Items
        # ====================================================================
        self.item_steel_rod = Item.objects.create(
            company=self.company_01,
            sku="STEEL-001",
            sub_category=self.subcat_steel,
            name="Steel Rod 12mm",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            min_stock_level=100,
            reorder_qty=500,
            is_active=True
        )
        
        self.item_cement = Item.objects.create(
            company=self.company_01,
            sku="CEMENT-001",
            sub_category=self.subcat_cement,
            name="Portland Cement 50kg",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=True,
            is_service=False,
            min_stock_level=50,
            reorder_qty=200,
            is_active=True
        )
        
        self.item_service = Item.objects.create(
            company=self.company_01,
            sku="SERVICE-001",
            sub_category=self.subcat_tools,
            name="Installation Service",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=False,
            is_service=True,
            is_active=True
        )
        
        self.item_inactive = Item.objects.create(
            company=self.company_01,
            sku="INACTIVE-001",
            sub_category=self.subcat_steel,
            name="Inactive Item",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            is_active=False
        )
        
        # Item for company_02
        self.item_c2 = Item.objects.create(
            company=self.company_02,
            sku="ITEM-C2-001",
            sub_category=self.subcat_c2,
            name="Item C2",
            base_uom=self.uom_box_c2,
            purchase_uom=self.uom_box_c2,
            sale_uom=self.uom_box_c2,
            is_stock_item=True,
            is_active=True
        )
        
        # ====================================================================
        # Mock Company Context
        # ====================================================================
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_company = self.company_patcher.start()
        self.addCleanup(self.company_patcher.stop)
        self.mock_company.return_value = self.mock_get_user_company

    def tearDown(self):
        super().tearDown()

    # ========================================================================
    # SUB-CATEGORY TESTS
    # ========================================================================

    def test_fetch_subcategories_success(self):
        """Test fetching all subcategories for authenticated user's company"""
        url = reverse('inventory_management:item-subcategory-fetch-subcategories')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        # Should return 3 subcategories for company_01
        self.assertEqual(len(results), 3)

        names = [subcat['name'] for subcat in results]
        self.assertIn('Steel Products', names)
        self.assertIn('Cement', names)
        self.assertIn('Tools', names)
        self.assertNotIn('SubCat C2', names)

    def test_fetch_subcategories_with_search(self):
        """Test searching subcategories by name"""
        url = reverse('inventory_management:item-subcategory-fetch-subcategories')
        response = self.client.get(url, {'company_id': str(self.company_01.id), 'search': 'Steel'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Steel Products')

    def test_fetch_subcategories_filter_by_category(self):
        """Test filtering subcategories by category"""
        url = reverse('inventory_management:item-subcategory-fetch-subcategories')
        response = self.client.get(url, {'company_id': str(self.company_01.id),
                                         'category_id': str(self.category_raw.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 2)  # Steel and Cement

    def test_create_subcategory_success(self):
        """Test creating a new subcategory successfully"""
        url = reverse('inventory_management:item-subcategory-create-subcategory')
        data = {
            'category': str(self.category_raw.id),
            'name': 'Bricks'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Bricks')
        self.assertEqual(response.data['category'], self.category_raw.id)

    def test_create_subcategory_duplicate_name_same_category(self):
        """Test that duplicate subcategory names in same category are rejected"""
        url = reverse('inventory_management:item-subcategory-create-subcategory')
        data = {
            'category': str(self.category_raw.id),
            'name': 'Steel Products'  # Already exists in this category
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_subcategory_duplicate_name_different_category(self):
        """Test that duplicate subcategory names in different categories are allowed"""
        url = reverse('inventory_management:item-subcategory-create-subcategory')
        data = {
            'category': str(self.category_finished.id),
            'name': 'Steel Products'  # Exists in category_raw, but not in category_finished
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_update_subcategory_success(self):
        """Test updating a subcategory successfully"""
        url = reverse('inventory_management:item-subcategory-update-subcategory',
                     kwargs={'pk': self.subcat_steel.id})
        data = {
            'name': 'Steel Products Updated'
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Steel Products Updated')

    def test_delete_subcategory_success(self):
        """Test deleting an unused subcategory successfully"""
        # Create a new subcategory with no items
        subcat = ItemSubCategory.objects.create(
            category=self.category_raw,
            name="To Delete"
        )
        
        url = reverse('inventory_management:item-subcategory-delete-subcategory',
                     kwargs={'pk': subcat.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(ItemSubCategory.objects.filter(id=subcat.id).exists())

    def test_delete_subcategory_with_items(self):
        """Test that subcategories with items cannot be deleted"""
        url = reverse('inventory_management:item-subcategory-delete-subcategory',
                     kwargs={'pk': self.subcat_steel.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    # ========================================================================
    # ITEM LIST/FETCH TESTS
    # ========================================================================

    def test_fetch_items_success(self):
        """Test fetching all items for authenticated user's company"""
        url = reverse('inventory_management:item-fetch-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        # Should return 4 items for company_01 (3 active + 1 inactive)
        self.assertEqual(len(results), 4)

        skus = [item['sku'] for item in results]
        self.assertIn('STEEL-001', skus)
        self.assertIn('CEMENT-001', skus)
        self.assertNotIn('ITEM-C2-001', skus)

    def test_fetch_items_with_search(self):
        """Test searching items by name or SKU"""
        url = reverse('inventory_management:item-fetch-items')
        company = {'company_id': str(self.company_01.id)}

        # Search by name
        response = self.client.get(url, {**company, 'search': 'Steel'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Steel Rod 12mm')

        # Search by SKU
        response = self.client.get(url, {**company, 'search': 'CEMENT-001'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['sku'], 'CEMENT-001')

    def test_fetch_items_filter_by_category(self):
        """Test filtering items by category"""
        url = reverse('inventory_management:item-fetch-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id),
                                         'category_id': str(self.category_raw.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 3)  # Steel, Cement, and Inactive item

    def test_fetch_items_filter_by_subcategory(self):
        """Test filtering items by subcategory"""
        url = reverse('inventory_management:item-fetch-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id),
                                         'sub_category_id': str(self.subcat_steel.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 2)  # Steel rod and inactive item

    def test_fetch_items_filter_by_status(self):
        """Test filtering items by active status"""
        url = reverse('inventory_management:item-fetch-items')
        company = {'company_id': str(self.company_01.id)}

        # Active only
        response = self.client.get(url, {**company, 'is_active': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 3)

        # Inactive only
        response = self.client.get(url, {**company, 'is_active': 'false'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_fetch_items_filter_by_type(self):
        """Test filtering items by type (stock/service)"""
        url = reverse('inventory_management:item-fetch-items')
        company = {'company_id': str(self.company_01.id)}

        # Stock items only
        response = self.client.get(url, {**company, 'is_stock_item': 'True'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 3)

        # Service items only
        response = self.client.get(url, {**company, 'is_service': 'True'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_fetch_items_sorting(self):
        """Test sorting items"""
        url = reverse('inventory_management:item-fetch-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id), 'sort_by': 'name'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Verify sorted by name
        names = [item['name'] for item in response.data['results']]
        self.assertEqual(names, sorted(names))

    def test_fetch_item_detail(self):
        """Test fetching detailed view of a single item"""
        url = reverse('inventory_management:item-fetch-item-detail',
                     kwargs={'pk': self.item_steel_rod.id})
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['sku'], 'STEEL-001')
        self.assertEqual(response.data['name'], 'Steel Rod 12mm')

    # ========================================================================
    # ITEM CREATE TESTS
    # ========================================================================

    def test_create_item_success(self):
        """Test creating a new item successfully (SKU is auto-generated)"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Fine Sand',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'min_stock_level': 1000,
            'reorder_qty': 5000,
            'is_active': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Fine Sand')
        # SKU is auto-generated from the sub-category code
        self.assertTrue(response.data['sku'])

    def test_create_item_auto_generates_sku(self):
        """Test that the SKU is auto-generated from the sub-category code (no client SKU)"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Test Item',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        sku = response.data['sku']
        self.assertTrue(sku)
        # Generated from the sub-category's code and is uppercase
        self.assertTrue(sku.startswith(self.subcat_cement.code))
        self.assertEqual(sku, sku.upper())

    def test_create_item_at_least_one_type_required(self):
        """Test that at least one item type is required"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'No Type Item',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': False,
            'is_service': False,
            'is_producible': False,
            'is_tool': False
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_item_stock_and_service_mutually_exclusive(self):
        """Test that stock and service items are mutually exclusive"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Both Type Item',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'is_service': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_item_negative_min_stock_level(self):
        """Test that negative min_stock_level is rejected"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Negative Stock',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'min_stock_level': -10
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_item_missing_required_fields(self):
        """Test creating item with missing required fields (e.g. sub_category / UoMs)"""
        url = reverse('inventory_management:item-create-item')

        # Company present but required masters (sub_category, UoMs) missing
        response = self.client.post(
            url, {'company': str(self.company_01.id), 'name': 'Test'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ========================================================================
    # ITEM UPDATE TESTS
    # ========================================================================

    def test_update_item_success(self):
        """Test updating an item successfully"""
        url = reverse('inventory_management:item-update-item',
                     kwargs={'pk': self.item_steel_rod.id})
        data = {
            'sku': 'STEEL-001',
            'sub_category': str(self.subcat_steel.id),
            'name': 'Steel Rod 12mm Updated',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'min_stock_level': 150
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Steel Rod 12mm Updated')
        self.assertEqual(response.data['data']['min_stock_level'], '150.000')

    def test_partial_update_item(self):
        """Test partial update (PATCH) of item"""
        url = reverse('inventory_management:item-update-item',
                     kwargs={'pk': self.item_steel_rod.id})
        data = {'name': 'Partially Updated'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Partially Updated')
        self.assertEqual(response.data['data']['sku'], 'STEEL-001')

    def test_update_item_change_type(self):
        """Test changing item type"""
        url = reverse('inventory_management:item-update-item',
                     kwargs={'pk': self.item_steel_rod.id})
        data = {
            'sku': 'STEEL-001',
            'sub_category': str(self.subcat_steel.id),
            'name': 'Steel Rod 12mm',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True,
            'is_producible': True  # Add producible type
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['data']['is_producible'])

    # ========================================================================
    # ITEM DELETE TESTS
    # ========================================================================

    def test_delete_item_soft_delete(self):
        """Test deleting item (soft delete - marks inactive)"""
        url = reverse('inventory_management:item-delete-item',
                     kwargs={'pk': self.item_steel_rod.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify item is marked inactive
        self.item_steel_rod.refresh_from_db()
        self.assertFalse(self.item_steel_rod.is_active)

    # ========================================================================
    # ITEM TOGGLE STATUS TESTS
    # ========================================================================

    def test_toggle_status_activate(self):
        """Test activating an inactive item"""
        url = reverse('inventory_management:item-toggle-status',
                     kwargs={'pk': self.item_inactive.id})
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        self.item_inactive.refresh_from_db()
        self.assertTrue(self.item_inactive.is_active)

    def test_toggle_status_deactivate(self):
        """Test deactivating an active item"""
        url = reverse('inventory_management:item-toggle-status',
                     kwargs={'pk': self.item_steel_rod.id})
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify status changed
        self.item_steel_rod.refresh_from_db()
        self.assertFalse(self.item_steel_rod.is_active)

    # ========================================================================
    # ITEM CLONE TESTS
    # ========================================================================

    def test_clone_item_success(self):
        """Test cloning an item: SKU is auto-generated, name can be overridden"""
        url = reverse('inventory_management:item-clone-item',
                     kwargs={'pk': self.item_steel_rod.id})
        data = {
            'new_name': 'Steel Rod 16mm'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['name'], 'Steel Rod 16mm')

        # SKU is auto-generated (non-empty) and distinct from the source item
        cloned_sku = response.data['data']['sku']
        self.assertTrue(cloned_sku)
        self.assertNotEqual(cloned_sku, self.item_steel_rod.sku)

        # Verify cloned item exists and inherited the source's masters
        cloned_item = Item.objects.get(sku=cloned_sku)
        self.assertEqual(cloned_item.base_uom, self.item_steel_rod.base_uom)
        self.assertEqual(cloned_item.sub_category, self.item_steel_rod.sub_category)

    def test_clone_item_with_default_name(self):
        """Test cloning item with no payload: default '(Copy)' name + auto SKU"""
        url = reverse('inventory_management:item-clone-item',
                     kwargs={'pk': self.item_steel_rod.id})
        data = {}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('(Copy)', response.data['data']['name'])
        self.assertTrue(response.data['data']['sku'])

    def test_clone_item_twice_generates_distinct_skus(self):
        """Cloning the same item twice auto-generates two distinct SKUs (no collision)"""
        url = reverse('inventory_management:item-clone-item',
                     kwargs={'pk': self.item_steel_rod.id})

        first = self.client.post(url, {}, format='json')
        second = self.client.post(url, {}, format='json')

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertNotEqual(first.data['data']['sku'], second.data['data']['sku'])

    # ========================================================================
    # BULK OPERATIONS TESTS
    # ========================================================================

    def test_bulk_activate_success(self):
        """Test bulk activating items"""
        url = reverse('inventory_management:item-bulk-activate')
        data = {
            'item_ids': [str(self.item_inactive.id)]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify items activated
        self.item_inactive.refresh_from_db()
        self.assertTrue(self.item_inactive.is_active)

    def test_bulk_activate_multiple_items(self):
        """Test bulk activating multiple items"""
        # Create another inactive item
        item2 = Item.objects.create(
            company=self.company_01,
            sku="INACTIVE-002",
            sub_category=self.subcat_steel,
            name="Inactive Item 2",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            is_active=False
        )
        
        url = reverse('inventory_management:item-bulk-activate')
        data = {
            'item_ids': [str(self.item_inactive.id), str(item2.id)]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify both items activated
        self.item_inactive.refresh_from_db()
        item2.refresh_from_db()
        self.assertTrue(self.item_inactive.is_active)
        self.assertTrue(item2.is_active)

    def test_bulk_deactivate_success(self):
        """Test bulk deactivating items"""
        url = reverse('inventory_management:item-bulk-deactivate')
        data = {
            'item_ids': [str(self.item_steel_rod.id)]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify items deactivated
        self.item_steel_rod.refresh_from_db()
        self.assertFalse(self.item_steel_rod.is_active)

    def test_bulk_operations_empty_list(self):
        """Test bulk operations with empty list"""
        url = reverse('inventory_management:item-bulk-activate')
        data = {
            'item_ids': []
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bulk_operations_company_isolation(self):
        """Bulk operations must not touch items in a company the user cannot access"""
        # Restrict the user's accessible companies to company_01 only,
        # so company_02's item is genuinely out of scope.
        self.mock_company.return_value = (self.company_01, [self.company_01])
        self.item_c2.is_active = False
        self.item_c2.save()

        url = reverse('inventory_management:item-bulk-activate')
        data = {
            'item_ids': [str(self.item_c2.id)]  # company the user cannot access
        }

        response = self.client.post(url, data, format='json')

        # Access denied — the operation must not succeed
        self.assertNotEqual(response.status_code, status.HTTP_200_OK)

        # Verify company_02's item was not activated
        self.item_c2.refresh_from_db()
        self.assertFalse(self.item_c2.is_active)

    # ========================================================================
    # COMPANY ISOLATION TESTS
    # ========================================================================

    def test_company_isolation_item_list(self):
        """Test that items are properly isolated by company"""
        url = reverse('inventory_management:item-fetch-items')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify all returned items belong to company_01
        for item in response.data['results']:
            self.assertEqual(item['company'], self.company_01.id)

    def test_company_isolation_item_create(self):
        """Test that items are created for the supplied company"""
        url = reverse('inventory_management:item-create-item')
        data = {
            'company': str(self.company_01.id),
            'sub_category': str(self.subcat_cement.id),
            'name': 'Isolation Test',
            'base_uom': str(self.uom_kg.id),
            'purchase_uom': str(self.uom_kg.id),
            'sale_uom': str(self.uom_kg.id),
            'is_stock_item': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify created for company_01
        item = Item.objects.get(id=response.data['id'])
        self.assertEqual(item.company, self.company_01)

    def test_company_isolation_subcategory_list(self):
        """Test that subcategories are properly isolated by company"""
        url = reverse('inventory_management:item-subcategory-fetch-subcategories')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify all belong to company_01's categories
        for subcat in response.data['results']:
            category = ItemCategory.objects.get(id=subcat['category'])
            self.assertEqual(category.company, self.company_01)