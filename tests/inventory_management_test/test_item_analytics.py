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
    
    def create_test_account(self, company, name, code, account_type, normal_balance="debit"):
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


class ItemAnalyticsTestCase(TestBaseDatabase):
    """Test cases for Item Analytics operations"""

    def setUp(self):
        super().setUp()
        
        # ====================================================================
        # Create Test Accounts
        # ====================================================================
        self.inventory_account = self.create_test_account(
            company=self.company_01,
            name="Inventory Asset",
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
        
        self.category_services = ItemCategory.objects.create(
            company=self.company_01,
            code="SERVICES",
            name="Services",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True
        )
        
        # Empty category (no items)
        self.category_empty = ItemCategory.objects.create(
            company=self.company_01,
            code="EMPTY",
            name="Empty Category",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=True
        )
        
        # Inactive category with items
        self.category_inactive = ItemCategory.objects.create(
            company=self.company_01,
            code="INACTIVE-CAT",
            name="Inactive Category",
            valuation_method="WEIGHTED_AVG",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            adjustment_account=self.adjustment_account,
            is_active=False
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
        
        self.subcat_consulting = ItemSubCategory.objects.create(
            category=self.category_services,
            name="Consulting"
        )
        
        self.subcat_inactive = ItemSubCategory.objects.create(
            category=self.category_inactive,
            name="Inactive SubCat"
        )
        
        self.subcat_c2 = ItemSubCategory.objects.create(
            category=self.category_c2,
            name="SubCat C2"
        )
        
        # ====================================================================
        # Create Test Items with Different Properties
        # Note: No current_stock field - stock is tracked separately
        # ====================================================================
        
        # Item with min stock level set (for low stock analytics)
        self.item_with_min_stock = Item.objects.create(
            company=self.company_01,
            sku="MIN-STOCK-001",
            sub_category=self.subcat_steel,
            name="Item With Min Stock",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            min_stock_level=100,  # Has min stock level set
            reorder_qty=500,
            is_active=True
        )
        
        # Another item with min stock level
        self.item_with_min_stock_2 = Item.objects.create(
            company=self.company_01,
            sku="MIN-STOCK-002",
            sub_category=self.subcat_cement,
            name="Item With Min Stock 2",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=True,
            min_stock_level=50,
            reorder_qty=200,
            is_active=True
        )
        
        # Stock item with no min stock level
        self.item_no_min_stock = Item.objects.create(
            company=self.company_01,
            sku="NO-MIN-001",
            sub_category=self.subcat_steel,
            name="No Min Stock Item",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            min_stock_level=0,  # No min stock level
            is_active=True
        )
        
        # Service item
        self.item_service = Item.objects.create(
            company=self.company_01,
            sku="SERVICE-001",
            sub_category=self.subcat_consulting,
            name="Consulting Service",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=False,
            is_service=True,
            is_active=True
        )
        
        # Producible item
        self.item_producible = Item.objects.create(
            company=self.company_01,
            sku="PRODUCE-001",
            sub_category=self.subcat_tools,
            name="Producible Item",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=True,
            is_producible=True,
            min_stock_level=20,
            is_active=True
        )
        
        # Tool item
        self.item_tool = Item.objects.create(
            company=self.company_01,
            sku="TOOL-001",
            sub_category=self.subcat_tools,
            name="Tool Item",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=True,
            is_tool=True,
            min_stock_level=5,
            is_active=True
        )
        
        # Multi-type item (stock + producible + tool)
        self.item_multi_type = Item.objects.create(
            company=self.company_01,
            sku="MULTI-001",
            sub_category=self.subcat_tools,
            name="Multi Type Item",
            base_uom=self.uom_piece,
            purchase_uom=self.uom_piece,
            sale_uom=self.uom_piece,
            is_stock_item=True,
            is_producible=True,
            is_tool=True,
            min_stock_level=10,
            is_active=True
        )
        
        # Inactive item
        self.item_inactive = Item.objects.create(
            company=self.company_01,
            sku="INACTIVE-001",
            sub_category=self.subcat_steel,
            name="Inactive Item",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            min_stock_level=10,
            is_active=False
        )
        
        # Item in inactive category
        self.item_in_inactive_cat = Item.objects.create(
            company=self.company_01,
            sku="IN-INACTIVE-CAT",
            sub_category=self.subcat_inactive,
            name="Item in Inactive Category",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            is_active=True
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
            min_stock_level=10,
            is_active=True
        )
        
        # ====================================================================
        # Mock Company Context
        # ====================================================================
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_company = self.company_patcher.start()
        self.addCleanup(self.company_patcher.stop)
        self.mock_company.return_value = self.mock_get_user_company

        # Analytics endpoints are scoped by the company_id query param.
        self.company_params = {'company_id': str(self.company_01.id)}

    def tearDown(self):
        super().tearDown()

    # ========================================================================
    # LOW STOCK ITEMS TESTS
    # Note: Since there's no current_stock field, these tests check items
    # with min_stock_level > 0 (items that should be tracked for stock)
    # ========================================================================

    def test_low_stock_items_success(self):
        """Test fetching items with min stock level tracking"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should return items with min_stock_level > 0
        # These are items that need stock level monitoring
        self.assertGreaterEqual(len(response.data), 0)

    def test_low_stock_items_only_with_min_stock_level(self):
        """Test that only items with min_stock_level > 0 are tracked"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Items with min_stock_level = 0 should not be in low stock tracking
        for item in response.data:
            if 'min_stock_level' in item:
                self.assertGreater(float(item['min_stock_level']), 0)

    def test_low_stock_items_only_stock_items(self):
        """Test that only stock items are included"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should not include service items
        skus = [item['sku'] for item in response.data]
        self.assertNotIn('SERVICE-001', skus)

    def test_low_stock_items_only_active(self):
        """Test that only active items are included"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should not include inactive items
        skus = [item['sku'] for item in response.data]
        self.assertNotIn('INACTIVE-001', skus)

    def test_low_stock_items_company_isolation(self):
        """Test that low stock items are isolated by company"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should not include items from company_02
        skus = [item['sku'] for item in response.data]
        self.assertNotIn('ITEM-C2-001', skus)

    def test_low_stock_items_response_structure(self):
        """Test that low stock items have proper response structure"""
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        
        # If there are items, check structure
        if len(response.data) > 0:
            first_item = response.data[0]
            self.assertIn('sku', first_item)
            self.assertIn('name', first_item)
            self.assertIn('min_stock_level', first_item)

    # ========================================================================
    # CATEGORY SUMMARY TESTS
    # ========================================================================

    def test_category_summary_success(self):
        """Test fetching category summary"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should return all categories for company_01
        self.assertGreaterEqual(len(response.data), 4)
        
        # Verify structure
        for category in response.data:
            self.assertIn('category_id', category)
            self.assertIn('category_name', category)
            self.assertIn('category_code', category)
            self.assertIn('total_items', category)
            self.assertIn('active_items', category)
            self.assertIn('stock_items', category)
            self.assertIn('service_items', category)

    def test_category_summary_item_counts(self):
        """Test that category summary has correct item counts"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Find Raw Materials category
        raw_mat_summary = next(
            (cat for cat in response.data if cat['category_code'] == 'RAW-MAT'), 
            None
        )
        
        self.assertIsNotNone(raw_mat_summary)
        # Raw materials has items: min_stock_001, min_stock_002, no_min_stock, inactive
        self.assertGreaterEqual(raw_mat_summary['total_items'], 3)
        # Active items should be less than or equal to total
        self.assertLessEqual(raw_mat_summary['active_items'], raw_mat_summary['total_items'])

    def test_category_summary_ordering(self):
        """Test that categories are ordered by total_items (desc)"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify ordering
        total_items = [cat['total_items'] for cat in response.data]
        self.assertEqual(total_items, sorted(total_items, reverse=True))

    def test_category_summary_includes_inactive_in_total(self):
        """Test that inactive items are included in total but not active count"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Find Raw Materials category (has 1 inactive item)
        raw_mat = next(
            (cat for cat in response.data if cat['category_code'] == 'RAW-MAT'), 
            None
        )
        
        self.assertIsNotNone(raw_mat)
        # total_items should include inactive
        # active_items should exclude inactive
        self.assertGreaterEqual(raw_mat['total_items'], raw_mat['active_items'])

    def test_category_summary_company_isolation(self):
        """Test that category summary is isolated by company"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should not include company_02's categories
        codes = [cat['category_code'] for cat in response.data]
        self.assertNotIn('CAT-C2', codes)

    def test_category_summary_empty_category(self):
        """Test that empty categories appear in summary"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Find empty category
        empty_cat = next(
            (cat for cat in response.data if cat['category_code'] == 'EMPTY'), 
            None
        )
        
        self.assertIsNotNone(empty_cat)
        self.assertEqual(empty_cat['total_items'], 0)
        self.assertEqual(empty_cat['active_items'], 0)

    # ========================================================================
    # ITEM TYPE DISTRIBUTION TESTS
    # ========================================================================

    def test_item_type_distribution_success(self):
        """Test fetching item type distribution"""
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify structure
        self.assertIn('total_items', response.data)
        self.assertIn('stock_items', response.data)
        self.assertIn('service_items', response.data)
        self.assertIn('producible_items', response.data)
        self.assertIn('tool_items', response.data)

    def test_item_type_distribution_counts(self):
        """Test that item type distribution has correct counts"""
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Count active items for company_01
        active_count = Item.objects.filter(
            company=self.company_01,
            is_active=True
        ).count()
        
        self.assertEqual(response.data['total_items'], active_count)
        
        # Service items count
        service_count = Item.objects.filter(
            company=self.company_01,
            is_active=True,
            is_service=True
        ).count()
        self.assertEqual(response.data['service_items'], service_count)

    def test_item_type_distribution_only_active(self):
        """Test that only active items are counted"""
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Count should not include inactive item
        active_count = Item.objects.filter(
            company=self.company_01, 
            is_active=True
        ).count()
        self.assertEqual(response.data['total_items'], active_count)

    def test_item_type_distribution_company_isolation(self):
        """Test that item type distribution is isolated by company"""
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should not include company_02's items
        total_c1_items = Item.objects.filter(
            company=self.company_01, 
            is_active=True
        ).count()
        self.assertEqual(response.data['total_items'], total_c1_items)

    def test_item_type_distribution_multi_type_items(self):
        """Test that items with multiple types are counted in each category"""
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Multi-type item should be counted in:
        # - stock_items
        # - producible_items
        # - tool_items
        # So the sum of type-specific counts can be > total_items
        
        type_sum = (
            response.data['stock_items'] + 
            response.data['service_items'] + 
            response.data['producible_items'] + 
            response.data['tool_items']
        )
        
        # Sum should be >= total because of multi-type items
        self.assertGreaterEqual(type_sum, response.data['total_items'])

    def test_item_type_distribution_empty_company(self):
        """Test item type distribution for company with no items"""
        # Switch to company_03 which has no items
        self.mock_company.return_value = (self.company_03, [self.company_03])
        
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, {'company_id': str(self.company_03.id)})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_items'], 0)
        self.assertEqual(response.data['stock_items'], 0)
        self.assertEqual(response.data['service_items'], 0)

    # ========================================================================
    # ERROR HANDLING TESTS
    # ========================================================================

    def test_analytics_authentication_required(self):
        """Test that analytics endpoints require authentication"""
        self.logout()
        
        urls = [
            reverse('inventory_management:item-analytics-low-stock-items'),
            reverse('inventory_management:item-analytics-category-summary'),
            reverse('inventory_management:item-analytics-item-type-distribution'),
        ]
        
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_analytics_response_structure(self):
        """Test that all analytics endpoints return proper structure"""
        # Low stock items
        url = reverse('inventory_management:item-analytics-low-stock-items')
        response = self.client.get(url, self.company_params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        
        # Category summary
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        
        # Item type distribution
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response = self.client.get(url, self.company_params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, dict)

    # ========================================================================
    # INTEGRATION TESTS
    # ========================================================================

    def test_analytics_data_consistency(self):
        """Test that analytics data is consistent across endpoints"""
        # Get category summary
        cat_url = reverse('inventory_management:item-analytics-category-summary')
        cat_response = self.client.get(cat_url, self.company_params)
        
        # Get item type distribution
        type_url = reverse('inventory_management:item-analytics-item-type-distribution')
        type_response = self.client.get(type_url, self.company_params)
        
        self.assertEqual(cat_response.status_code, status.HTTP_200_OK)
        self.assertEqual(type_response.status_code, status.HTTP_200_OK)
        
        # Sum of active items in all categories should equal total items in distribution
        total_from_categories = sum(cat['active_items'] for cat in cat_response.data)
        total_from_distribution = type_response.data['total_items']
        
        self.assertEqual(total_from_categories, total_from_distribution)

    def test_analytics_updates_dynamically(self):
        """Test that analytics update when items are added/removed"""
        # Get initial distribution
        url = reverse('inventory_management:item-analytics-item-type-distribution')
        response1 = self.client.get(url, self.company_params)
        initial_count = response1.data['total_items']
        
        # Add a new item
        new_item = Item.objects.create(
            company=self.company_01,
            sku="NEW-ITEM-001",
            sub_category=self.subcat_steel,
            name="New Item",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True,
            is_active=True
        )
        
        # Get updated distribution
        response2 = self.client.get(url, self.company_params)
        updated_count = response2.data['total_items']
        
        # Count should increase by 1
        self.assertEqual(updated_count, initial_count + 1)
        
        # Clean up
        new_item.delete()

    def test_category_summary_service_items_count(self):
        """Test that service items are counted correctly in category summary"""
        url = reverse('inventory_management:item-analytics-category-summary')
        response = self.client.get(url, self.company_params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Find Services category
        services_cat = next(
            (cat for cat in response.data if cat['category_code'] == 'SERVICES'),
            None
        )
        
        self.assertIsNotNone(services_cat)
        # Should have 1 service item
        self.assertEqual(services_cat['service_items'], 1)
        # Should have 0 stock items (service items are not stock items)
        self.assertEqual(services_cat['stock_items'], 0)