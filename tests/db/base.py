from rest_framework.test import APITestCase
from accounting.models import FiscalYear,FiscalPeriod
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot
from unittest.mock import patch
from datetime import date

class TestBaseDatabase(APITestCase):

    def setUp(self):
        super().setUp()
        
        # Mock HRM authentication for each test
        self.patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate_token = self.patcher.start()
        
        # Create test companies
        self.company_01 = CompanyModelSnapShot.objects.create(
            reference_id="1",
            company_name="Tanvir Constructions Ltd",
        )
        
        self.company_02 = CompanyModelSnapShot.objects.create(
            reference_id="2",
            company_name="ABC Industries Ltd",
        )

        self.company_03 = CompanyModelSnapShot.objects.create(
            reference_id="1",
            company_name="XYZ Industries Ltd",
        )
        
        self.location_01 = LocationModelSnapshot.objects.create(
            reference_id = "1",
            company_reference_id = "1",
            company_name = "Tanvir Constructions Ltd",
            location_name = "Head Office"
        )

        self.location_02 = LocationModelSnapshot.objects.create(
            reference_id = "2",
            company_reference_id = "1",
            company_name = "Tanvir Constructions Ltd",
            location_name = "AWT"
        )

        # Create test fiscal years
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
<<<<<<< HEAD
            fiscal_year=self.fiscal_year_01,
            name='Test Fiscal Period 01',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 3, 31),  # for example, Q3 within fiscal year
=======
            fiscal_year = self.fiscal_year_01,
            name = 'Test Fiscal Period 01',
            start_date = "2024-09-01",
            end_date = "2024-10-31",
>>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152
            status="OPEN"
        )

        
        # Mock user data returned by HRM
        self.mock_user_data = {
            'user_id': 123,
            'username': '123',
            'email': '213@example.com',
            'company_id': 1,
            'company_name': 'Tanvir Constructions Ltd',
            'location_id':1
        }

        self.mock_get_user_company = (
            self.company_01, 
            [self.company_01, self.company_02]
        )

        self.mock_get_user_location = (
            self.location_01,
            [self.location_01,self.location_02]
        )
        
        # Configure mock to return user data
        self.mock_validate_token.return_value = self.mock_user_data
        
        # Test token and base URL
        self.test_token = "test_jwt_token_123"
        self.authenticate()
    
    def authenticate(self):
        """Add authentication header to client"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.test_token}')

    def logout(self):
        self.client.credentials()
    
    def tearDown(self):
        """Clean up"""
        self.patcher.stop()
        self.client.credentials()
        super().tearDown()