"""
Shared base test class for Planning & Forecasting API tests.

Mocks the two cross-service dependencies (HRM permission check and company
access resolution) and the HRM auth token, then seeds a company + employee.
"""
from rest_framework.test import APITestCase
from unittest.mock import patch

from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot


class PlanningAPITestBase(APITestCase):

    def setUp(self):
        super().setUp()

        # Allow all permission checks.
        self.permission_patcher = patch('permission_manager.client.HRMPermissionClient.check_user_permission')
        self.mock_permission = self.permission_patcher.start()
        self.mock_permission.return_value = True

        # Mock HRM token validation.
        self.auth_patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate = self.auth_patcher.start()
        self.mock_validate.return_value = {
            'user_id': 123, 'username': '123', 'email': 'dev@example.com',
            'company_id': 1, 'company_name': 'Tanvir Constructions Ltd', 'location_id': 1,
        }

        # Companies / location / employee.
        self.company_01 = CompanyModelSnapShot.objects.create(reference_id="1", company_name="Tanvir Constructions Ltd")
        self.company_02 = CompanyModelSnapShot.objects.create(reference_id="2", company_name="ABC Industries Ltd")
        self.location_01 = LocationModelSnapshot.objects.create(
            reference_id="1", company_reference_id="1", company_name="Tanvir Constructions Ltd", location_name="Head Office"
        )
        self.employee_01 = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-001", employee_full_name="Alice Planner",
            employee_status="active", company_reference_id="1",
        )

        # Deterministic company access.
        self.company_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
        self.mock_company = self.company_patcher.start()
        self.mock_company.return_value = (self.company_01, [self.company_01, self.company_02])

        self.client.credentials(HTTP_AUTHORIZATION='Bearer test_jwt_token_123')

    def tearDown(self):
        self.permission_patcher.stop()
        self.auth_patcher.stop()
        self.company_patcher.stop()
        self.client.credentials()
        super().tearDown()
