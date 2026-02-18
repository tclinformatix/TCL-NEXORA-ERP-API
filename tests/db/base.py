from rest_framework.test import APITestCase
from accounting.models import FiscalYear, FiscalPeriod
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot
from authentication.user_handler import UserHandler
from unittest.mock import patch
from datetime import date



class TestBaseDatabase(APITestCase):
    """
    Base class with:
    - Mocked authentication
    - Company & location snapshots
    - Fiscal year & period
    """

    def setUp(self):
        super().setUp()

        # --------------------------------------------------
        # Mock HRM token validation
        # --------------------------------------------------
        self.patcher_validate_token = patch(
            'authentication.client.HRMAuthClient.validate_token'
        )
        self.mock_validate_token = self.patcher_validate_token.start()

        # --------------------------------------------------
        # Companies
        # --------------------------------------------------
        self.company_01 = CompanyModelSnapShot.objects.create(
            reference_id="1",
            company_name="Tanvir Constructions Ltd"
        )
        self.company_02 = CompanyModelSnapShot.objects.create(
            reference_id="2",
            company_name="ABC Industries Ltd"
        )
        self.company_03 = CompanyModelSnapShot.objects.create(
            reference_id="3",
            company_name="XYZ Industries Ltd"
        )

        # --------------------------------------------------
        # Locations
        # --------------------------------------------------
        self.location_01 = LocationModelSnapshot.objects.create(
            reference_id="1",
            company_reference_id="1",
            company_name="Tanvir Constructions Ltd",
            location_name="Head Office"
        )
        self.location_02 = LocationModelSnapshot.objects.create(
            reference_id="2",
            company_reference_id="1",
            company_name="Tanvir Constructions Ltd",
            location_name="AWT"
        )

        # --------------------------------------------------
        # Fiscal Years
        # --------------------------------------------------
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

        # --------------------------------------------------
        # Fiscal Period
        # --------------------------------------------------
        self.fiscal_period_01 = FiscalPeriod.objects.create(
            fiscal_year=self.fiscal_year_01,
            name='January 2024',
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
            status="OPEN"
        )

        # --------------------------------------------------
        # Mock user token payload (HRM)
        # --------------------------------------------------
        self.mock_user_data = {
            'user_id': 123,
            'username': '123',
            'email': '213@example.com',
            'company_id': 1,
            'company_name': 'Tanvir Constructions Ltd',
            'location_id': 1,
        }

        self.mock_validate_token.return_value = self.mock_user_data

        # --------------------------------------------------
        # 🔥 CRITICAL FIX:
        # Mock UserHandler.prepare_user_data
        # --------------------------------------------------
        self.patcher_prepare_user = patch.object(
            UserHandler,
            'prepare_user_data',
            return_value={
                'user_company': self.company_01,
                'user_location': self.location_01,
                'user_companies': [self.company_01, self.company_02],
                'user_locations': [self.location_01, self.location_02],
            }
        )
        self.patcher_prepare_user.start()

        # --------------------------------------------------
        # Authenticate test client
        # --------------------------------------------------
        self.test_token = "test_jwt_token_123"
        self.authenticate()
        
        
    # ==================================================
    # Authentication helpers
    # ==================================================
    def authenticate(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f'Bearer {self.test_token}'
        )

    def logout(self):
        self.client.credentials()
    # ==================================================
    # Cleanup
    # ==================================================
    def tearDown(self):
        self.patcher_validate_token.stop()
        self.patcher_prepare_user.stop()
        self.client.credentials()
        super().tearDown()
