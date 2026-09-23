"""
Shared base test class for Planning & Forecasting API tests.

Mocks the two cross-service dependencies (HRM permission check and company
access resolution) and the HRM auth token, then seeds a company + employee.
"""
from rest_framework.test import APITestCase
from unittest.mock import patch

from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot


class _AllActions(dict):
    """Every feature grants every action — the map form of "allow everything"."""

    def get(self, key, default=None):  # noqa: D102 - dict protocol
        return ['view', 'create', 'update', 'delete', 'submit', 'approve',
                'freeze', 'export', 'audit-view', 'audit-view-model']

    def __getitem__(self, key):
        return self.get(key)

    def __bool__(self):
        # It holds no keys but answers every lookup, so it must not read as
        # "empty" to code that tests the mapping for truthiness.
        return True


class PlanningAPITestBase(APITestCase):

    def setUp(self):
        super().setUp()

        # Allow all permission checks.
        self.permission_patcher = patch('permission_manager.client.HRMPermissionClient.check_user_permission')
        self.mock_permission = self.permission_patcher.start()
        self.mock_permission.return_value = True

        # The report catalogue asks HRM for the caller's whole feature→actions
        # map in one call rather than probing each definition, so allowing
        # `check_user_permission` alone is no longer enough to see any report.
        # A defaultdict of every action keeps this open the same way.
        self.permissions_map_patcher = patch(
            'permission_manager.client.HRMPermissionClient.get_user_permissions')
        self.mock_permissions_map = self.permissions_map_patcher.start()
        self.mock_permissions_map.side_effect = lambda *a, **kw: _AllActions()

        # Mock HRM token validation.
        self.auth_patcher = patch('authentication.client.HRMAuthClient.validate_token')
        self.mock_validate = self.auth_patcher.start()
        # The acting user must BE the employee this fixture creates below: `username`
        # is what utils copy into `created_by` (an FK whose primary key is
        # EmployeeModelSnapshot.employee_id), and `employee_id` is what the signatory
        # layer and construction utils look the actor up by. Leaving them as '123'
        # made every create 400 on "Invalid pk" and every signatory read raise
        # "requires employee profile or superuser access".
        self.mock_validate.return_value = {
            'user_id': 123, 'username': 'EMP-001', 'email': 'dev@example.com',
            'employee_id': 'EMP-001', 'is_superuser': False,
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

        # ...and location access. Planning reads are scoped by BOTH company and
        # location (a project code alone must not reach another site's plan), so
        # a fixture that stubs only the company leaves the acting user with no
        # locations and every per-project read correctly returns nothing.
        self.location_patcher = patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location')
        self.mock_location = self.location_patcher.start()
        self.mock_location.return_value = (self.location_01, [self.location_01])

        self.client.credentials(HTTP_AUTHORIZATION='Bearer test_jwt_token_123')

    def tearDown(self):
        self.permission_patcher.stop()
        self.permissions_map_patcher.stop()
        self.auth_patcher.stop()
        self.company_patcher.stop()
        self.location_patcher.stop()
        self.client.credentials()
        super().tearDown()
