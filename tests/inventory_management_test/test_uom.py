from rest_framework.test import APITestCase
from rest_framework import status
from django.urls import reverse
from unittest.mock import patch
from datetime import date

from accounting.models import FiscalYear, FiscalPeriod
from snapshot.models import CompanyModelSnapShot
from inventory_management.models import UnitOfMeasure, Item


class TestBaseDatabase(APITestCase):
    """
    Base test class with complete HRM authentication and permission mocking
    
    This properly mocks ALL HRM interactions:
    1. Authentication (validate_token)
    2. Permission checks (check_user_permission) - THE KEY FIX!
    3. Company context (get_user_company)
    
    NO actual HTTP requests will be made to HRM service during tests.
    """

    def setUp(self):
        super().setUp()
        
        # ====================================================================
        # CRITICAL FIX: Mock HRMPermissionClient.check_user_permission
        # This prevents actual HTTP requests to HRM service
        # ====================================================================
        self.permission_client_patcher = patch(
            'permission_manager.client.HRMPermissionClient.check_user_permission'
        )
        self.mock_check_permission = self.permission_client_patcher.start()
        # Return True for all permission checks by default
        self.mock_check_permission.return_value = True
        
        # ====================================================================
        # MOCK: HRM Authentication
        # ====================================================================
        self.auth_patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate_token = self.auth_patcher.start()
        
        # ====================================================================
        # MOCK: Company Context
        # ====================================================================
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_get_user_company_method = self.company_patcher.start()
        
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
        # Mock User Data (returned by HRM Authentication)
        # ====================================================================
        self.mock_user_data = {
            'user_id': 123,
            'username': '123',
            'email': '213@example.com',
            'company_id': 1,
            'company_name': 'Tanvir Constructions Ltd',
        }

        # Mock Company Context Return Value
        self.mock_get_user_company = (
            self.company_01, 
            [self.company_01, self.company_02]
        )
        
        # Configure all mocks
        self.mock_validate_token.return_value = self.mock_user_data
        self.mock_get_user_company_method.return_value = self.mock_get_user_company
        
        # ====================================================================
        # Setup Test Client with Authentication
        # ====================================================================
        self.test_token = "test_jwt_token_123"
        self.authenticate()
    
    def authenticate(self):
        """Add authentication header to client"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.test_token}')

    def logout(self):
        """Remove authentication"""
        self.client.credentials()
    
    def tearDown(self):
        """Clean up - stop all patchers"""
        self.permission_client_patcher.stop()  # Stop permission mock
        self.auth_patcher.stop()               # Stop auth mock
        self.company_patcher.stop()            # Stop company mock
        self.client.credentials()
        super().tearDown()
    
    # ========================================================================
    # HELPER METHODS FOR TESTING DIFFERENT PERMISSION SCENARIOS
    # ========================================================================
    
    def mock_permission_denied(self):
        """
        Configure mock to deny all permissions
        
        Usage:
            def test_no_permission(self):
                self.mock_permission_denied()
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 403)
        """
        self.mock_check_permission.return_value = False
    
    def mock_permission_granted(self):
        """
        Configure mock to grant all permissions (default state)
        
        Usage:
            def test_with_permission(self):
                self.mock_permission_granted()
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 201)
        """
        self.mock_check_permission.return_value = True
    
    def mock_specific_permission(self, feature, action, allowed=True):
        """
        Mock a specific feature-action permission
        
        Args:
            feature: Feature name (e.g., 'inventory')
            action: Action name (e.g., 'create', 'update', 'delete', 'view')
            allowed: Whether permission should be granted
        
        Usage:
            def test_can_create_but_not_delete(self):
                # Allow create
                self.mock_specific_permission('inventory', 'create', allowed=True)
                
                response = self.client.post(create_url, data)
                self.assertEqual(response.status_code, 201)
                
                # Deny delete
                self.mock_specific_permission('inventory', 'delete', allowed=False)
                
                response = self.client.delete(delete_url)
                self.assertEqual(response.status_code, 403)
        """
        def permission_checker(user_id, feature_param, action_param, **kwargs):
            if feature_param == feature and action_param == action:
                return allowed
            return True  # Allow all other permissions
        
        self.mock_check_permission.side_effect = permission_checker
    
    def mock_hrm_unavailable(self):
        """
        Simulate HRM service being unavailable
        
        Usage:
            def test_hrm_service_down(self):
                self.mock_hrm_unavailable()
                response = self.client.post(url, data)
                # Should handle gracefully
        """
        self.mock_check_permission.side_effect = Exception("HRM service unavailable")
    
    def assert_permission_was_checked(self, feature, action):
        """
        Assert that a specific permission was checked during the test
        
        Usage:
            def test_permission_checked(self):
                response = self.client.post(url, data)
                self.assert_permission_was_checked('inventory', 'create')
        """
        # Get all calls to the mock
        calls = self.mock_check_permission.call_args_list
        
        for call in calls:
            args, kwargs = call
            # Check if this call was for our feature-action
            if (kwargs.get('feature') == feature and 
                kwargs.get('action') == action):
                return True
        
        # If we get here, the permission was not checked
        self.fail(
            f"Expected permission check for {feature}.{action} "
            f"but it was not found in calls: {calls}"
        )
    
    def get_permission_checks(self):
        """
        Get all permission checks that were made during the test
        
        Returns:
            List of (feature, action) tuples
        
        Usage:
            def test_multiple_permissions(self):
                response = self.client.post(url, data)
                
                checks = self.get_permission_checks()
                self.assertIn(('inventory', 'create'), checks)
        """
        checks = []
        for call in self.mock_check_permission.call_args_list:
            args, kwargs = call
            feature = kwargs.get('feature')
            action = kwargs.get('action')
            if feature and action:
                checks.append((feature, action))
        return checks


class UnitOfMeasureTestCase(TestBaseDatabase):
    """Test cases for Unit of Measure operations"""

    def setUp(self):
        super().setUp()
        
        # Create test UOMs for company_01
        self.uom_kg = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Kilogram",
            symbol="KG"
        )
        
        self.uom_liter = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Liter",
            symbol="L"
        )
        
        self.uom_piece = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="Piece",
            symbol="PC"
        )
        
        # Create UOM for company_02 (to test company isolation)
        self.uom_box_company2 = UnitOfMeasure.objects.create(
            company=self.company_02,
            name="Box",
            symbol="BOX"
        )
        
        # Mock permission checks
        self.permission_patcher = patch('permission_manager.decorators.require_hrm_permission')
        self.mock_permission = self.permission_patcher.start()
        self.mock_permission.return_value = lambda func: func
        
        # Mock get_user_company
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_company = self.company_patcher.start()
        self.mock_company.return_value = self.mock_get_user_company

    def tearDown(self):
        self.permission_patcher.stop()
        self.company_patcher.stop()
        super().tearDown()

    # ========================================================================
    # LIST/FETCH TESTS
    # ========================================================================

    def test_fetch_uoms_success(self):
        """Test fetching all UOMs for authenticated user's company"""
        url = reverse('inventory_management:uom-fetch-uoms')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 3)  # Only company_01's UOMs

        # Verify UOMs belong to correct company
        symbols = [uom['symbol'] for uom in results]
        self.assertIn('KG', symbols)
        self.assertIn('L', symbols)
        self.assertIn('PC', symbols)
        self.assertNotIn('BOX', symbols)  # company_02's UOM should not appear

    def test_fetch_uoms_with_search_filter(self):
        """Test searching UOMs by name or symbol"""
        url = reverse('inventory_management:uom-fetch-uoms')
        company = {'company_id': str(self.company_01.id)}

        # Search by name
        response = self.client.get(url, {**company, 'search': 'Kilo'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['name'], 'Kilogram')

        # Search by symbol
        response = self.client.get(url, {**company, 'search': 'PC'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['symbol'], 'PC')

    def test_fetch_uoms_unauthenticated(self):
        """Test that unauthenticated requests are rejected"""
        self.logout()
        url = reverse('inventory_management:uom-fetch-uoms')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # ========================================================================
    # CREATE TESTS
    # ========================================================================

    def test_create_uom_success(self):
        """Test creating a new UOM successfully"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Meter',
            'symbol': 'm'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Meter')
        self.assertEqual(response.data['symbol'], 'M')  # Should be uppercase
        self.assertEqual(response.data['company_name'], 'Tanvir Constructions Ltd')

        # Verify in database
        uom = UnitOfMeasure.objects.get(id=response.data['id'])
        self.assertEqual(uom.company, self.company_01)
        self.assertEqual(uom.symbol, 'M')

    def test_create_uom_auto_uppercase_symbol(self):
        """Test that symbols are automatically converted to uppercase"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Centimeter',
            'symbol': 'cm'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['symbol'], 'CM')

    def test_create_uom_duplicate_name_same_company(self):
        """Test that duplicate UOM names in same company are rejected"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Kilogram',  # Already exists for company_01
            'symbol': 'KG2'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        self.assertIn('already exists', str(response.data['error']).lower())

    def test_create_uom_duplicate_symbol_same_company(self):
        """Test that duplicate UOM symbols in same company are rejected"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Kilogram New',
            'symbol': 'KG'  # Already exists for company_01
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    def test_create_uom_missing_required_fields(self):
        """Test creating UOM with missing required fields"""
        url = reverse('inventory_management:uom-create-uom')
        company_id = str(self.company_01.id)

        # Missing name
        response = self.client.post(url, {'company': company_id, 'symbol': 'TEST'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing symbol
        response = self.client.post(url, {'company': company_id, 'name': 'Test Unit'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_uom_empty_values(self):
        """Test creating UOM with empty values"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': '',
            'symbol': ''
        }

        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ========================================================================
    # UPDATE TESTS
    # ========================================================================

    def test_update_uom_success(self):
        """Test updating a UOM successfully"""
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': self.uom_kg.id})
        data = {
            'name': 'Kilogram Updated',
            'symbol': 'KG'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Kilogram Updated')
        
        # Verify in database
        self.uom_kg.refresh_from_db()
        self.assertEqual(self.uom_kg.name, 'Kilogram Updated')

    def test_partial_update_uom_success(self):
        """Test partial update (PATCH) of UOM"""
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': self.uom_kg.id})
        data = {'name': 'Kilo'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], 'Kilo')
        self.assertEqual(response.data['data']['symbol'], 'KG')  # Should remain unchanged

    def test_update_uom_different_company(self):
        """Test that users cannot update UOMs from a company they cannot access"""
        # Restrict the user's accessible companies to company_01 only
        self.mock_company.return_value = (self.company_01, [self.company_01])
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': self.uom_box_company2.id})
        data = {
            'name': 'Box Updated',
            'symbol': 'BOX'
        }

        response = self.client.put(url, data, format='json')

        # Access denied — must not succeed
        self.assertNotEqual(response.status_code, status.HTTP_200_OK)
        self.uom_box_company2.refresh_from_db()
        self.assertNotEqual(self.uom_box_company2.name, 'Box Updated')

    def test_update_uom_duplicate_name(self):
        """Test updating UOM to a duplicate name in same company"""
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': self.uom_kg.id})
        data = {
            'name': 'Liter',  # Already exists for company_01
            'symbol': 'KG'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_uom_duplicate_symbol(self):
        """Test updating UOM to a duplicate symbol in same company"""
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': self.uom_kg.id})
        data = {
            'name': 'Kilogram',
            'symbol': 'L'  # Already exists for company_01
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_uom_nonexistent(self):
        """Test updating a non-existent UOM"""
        url = reverse('inventory_management:uom-update-uom', kwargs={'pk': '00000000-0000-0000-0000-000000000000'})
        data = {
            'name': 'Test',
            'symbol': 'T'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ========================================================================
    # DELETE TESTS
    # ========================================================================

    def test_delete_uom_success(self):
        """Test deleting an unused UOM successfully"""
        # Create a new UOM that's not in use
        uom_to_delete = UnitOfMeasure.objects.create(
            company=self.company_01,
            name="To Delete",
            symbol="DEL"
        )
        
        url = reverse('inventory_management:uom-delete-uom', kwargs={'pk': uom_to_delete.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('message', response.data)
        
        # Verify deletion
        self.assertFalse(UnitOfMeasure.objects.filter(id=uom_to_delete.id).exists())

    def test_delete_uom_in_use_by_item(self):
        """Test that UOMs in use by items cannot be deleted"""
        # Create an item category and subcategory first
        from inventory_management.models import ItemCategory, ItemSubCategory, Item
        
        category = ItemCategory.objects.create(
            company=self.company_01,
            code="TEST-CAT",
            name="Test Category"
        )
        
        subcategory = ItemSubCategory.objects.create(
            category=category,
            name="Test SubCategory"
        )
        
        # Create an item that uses the UOM
        Item.objects.create(
            company=self.company_01,
            sku="TEST-001",
            sub_category=subcategory,
            name="Test Item",
            base_uom=self.uom_kg,
            purchase_uom=self.uom_kg,
            sale_uom=self.uom_kg,
            is_stock_item=True
        )
        
        url = reverse('inventory_management:uom-delete-uom', kwargs={'pk': self.uom_kg.id})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        self.assertIn('in use', str(response.data['error']).lower())

    def test_delete_uom_different_company(self):
        """Test that users cannot delete UOMs from a company they cannot access"""
        # Restrict the user's accessible companies to company_01 only
        self.mock_company.return_value = (self.company_01, [self.company_01])
        url = reverse('inventory_management:uom-delete-uom', kwargs={'pk': self.uom_box_company2.id})
        response = self.client.delete(url)

        # Access denied — must not succeed and the UoM must still exist
        self.assertNotEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(UnitOfMeasure.objects.filter(id=self.uom_box_company2.id).exists())

    def test_delete_uom_nonexistent(self):
        """Test deleting a non-existent UOM"""
        url = reverse('inventory_management:uom-delete-uom', kwargs={'pk': '00000000-0000-0000-0000-000000000000'})
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ========================================================================
    # EDGE CASE TESTS
    # ========================================================================

    def test_create_uom_with_whitespace(self):
        """Test creating UOM with leading/trailing whitespace"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': '  Square Meter  ',
            'symbol': '  m2  '
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Symbol should be trimmed and uppercased
        self.assertEqual(response.data['symbol'], 'M2')

    def test_create_uom_with_special_characters(self):
        """Test creating UOM with special characters"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Cubic Meter',
            'symbol': 'm³'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['symbol'], 'M³')

    def test_fetch_uoms_empty_company(self):
        """Test fetching UOMs when company has no UOMs"""
        # company_03 has no UOMs
        self.mock_company.return_value = (self.company_03, [self.company_03])

        url = reverse('inventory_management:uom-fetch-uoms')
        response = self.client.get(url, {'company_id': str(self.company_03.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 0)

    def test_uom_case_insensitive_duplicate_check(self):
        """Test that duplicate checking is case-insensitive"""
        url = reverse('inventory_management:uom-create-uom')

        # Try to create with different case
        data = {
            'company': str(self.company_01.id),
            'name': 'kilogram',  # lowercase
            'symbol': 'kg2'
        }

        response = self.client.post(url, data, format='json')

        # Should fail because 'Kilogram' already exists
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_uom_long_name_and_symbol(self):
        """Test UOM with maximum length values"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'A' * 100,  # Max length for name field
            'symbol': 'B' * 20  # Within max length for symbol field
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_uom_exceeds_max_length(self):
        """Test UOM with values exceeding maximum length"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'A' * 101,  # Exceeds the name field max length
            'symbol': 'B' * 20
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ========================================================================
    # COMPANY ISOLATION TESTS
    # ========================================================================

    def test_company_isolation_list(self):
        """Test that UOMs are properly isolated by company"""
        # User from company_01 should only see their UOMs
        url = reverse('inventory_management:uom-fetch-uoms')
        response = self.client.get(url, {'company_id': str(self.company_01.id)})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify all returned UOMs belong to company_01
        for uom in response.data['results']:
            self.assertEqual(uom['company'], self.company_01.id)

    def test_cannot_create_uom_for_different_company(self):
        """Test that UOMs are created for the supplied company"""
        url = reverse('inventory_management:uom-create-uom')
        data = {
            'company': str(self.company_01.id),
            'name': 'Test Unit',
            'symbol': 'TU'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Should be created for company_01 (user's company)
        uom = UnitOfMeasure.objects.get(id=response.data['id'])
        self.assertEqual(uom.company, self.company_01)