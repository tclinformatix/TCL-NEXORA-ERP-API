from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from decimal import Decimal

from project_management.models import ProjectType, Project, ProjectWorks
from accounting.models import FiscalYear,FiscalPeriod
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot
from django.contrib.auth import get_user_model
from unittest.mock import patch

from tests.db.base import TestBaseDatabase

User = get_user_model()


class DashboardViewSetTestCase(TestBaseDatabase):
    """Test cases for Dashboard ViewSet"""
    
    def setUp(self):
        super().setUp()
        # Re-apply auth credentials after instantiating a fresh client
        # (otherwise the Bearer token set by the base setUp is discarded).
        self.client = APIClient()
        self.authenticate()
        # Resolve the user's company deterministically (mirrors other API tests).
        self.company_patcher = patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company'
        )
        self.mock_company = self.company_patcher.start()
        self.mock_company.return_value = self.mock_get_user_company
        self.addCleanup(self.company_patcher.stop)
        # `get-company-dashboard` is gated on `project:view`, and the decorator
        # resolves that by round-tripping to HRM over HMAC -- which no test
        # environment can reach. Granting it here keeps this test about the
        # payload, which is what it was written to check.
        self.permission_patcher = patch(
            'permission_manager.decorators.HRMPermissionClient.check_user_permission',
            return_value=True,
        )
        self.permission_patcher.start()
        self.addCleanup(self.permission_patcher.stop)
        # Create test location
        self.location = LocationModelSnapshot.objects.create(
            reference_id='LOC001',
            location_name='Test Location',
            health='active'
        )
        
        # Create multiple project types
        self.project_type_1 = ProjectType.objects.create(
            company=self.company_01,
            type_name='Construction'
        )
        
        self.project_type_2 = ProjectType.objects.create(
            company=self.company_01,
            type_name='Renovation'
        )
        
        self.project_type_3 = ProjectType.objects.create(
            company=self.company_01,
            type_name='Infrastructure'
        )
        
        # Create multiple projects
        self.project_1 = Project.objects.create(
            project_code='PROJ-001',
            project_type=self.project_type_1,
            project_location=self.location,
            project_name='Office Building',
            project_value=Decimal('5000000.00')
        )
        
        self.project_2 = Project.objects.create(
            project_code='PROJ-002',
            project_type=self.project_type_1,
            project_name='Shopping Mall',
            project_value=Decimal('10000000.00')
        )
        
        self.project_3 = Project.objects.create(
            project_code='PROJ-003',
            project_type=self.project_type_2,
            project_name='Warehouse Renovation',
            project_value=Decimal('2000000.00')
        )
        
        self.project_4 = Project.objects.create(
            project_code='PROJ-004',
            project_type=self.project_type_3,
            project_name='Road Infrastructure',
            project_value=Decimal('15000000.00')
        )
        
        # Create works with different statuses
        # Project 1 works
        ProjectWorks.objects.create(
            project_work_id='WORK-001',
            project=self.project_1,
            project_work_name='Foundation',
            project_work_status='pending'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-002',
            project=self.project_1,
            project_work_name='Structure',
            project_work_status='in_progress'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-003',
            project=self.project_1,
            project_work_name='Roofing',
            project_work_status='completed'
        )
        
        # Project 2 works
        ProjectWorks.objects.create(
            project_work_id='WORK-004',
            project=self.project_2,
            project_work_name='Site Preparation',
            project_work_status='completed'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-005',
            project=self.project_2,
            project_work_name='Foundation',
            project_work_status='in_progress'
        )
        
        # Project 3 works
        ProjectWorks.objects.create(
            project_work_id='WORK-006',
            project=self.project_3,
            project_work_name='Demolition',
            project_work_status='completed'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-007',
            project=self.project_3,
            project_work_name='Renovation',
            project_work_status='planned'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-008',
            project=self.project_3,
            project_work_name='Painting',
            project_work_status='pending'
        )
        
        # Project 4 works
        ProjectWorks.objects.create(
            project_work_id='WORK-009',
            project=self.project_4,
            project_work_name='Surveying',
            project_work_status='completed'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-010',
            project=self.project_4,
            project_work_name='Excavation',
            project_work_status='in_progress'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-011',
            project=self.project_4,
            project_work_name='Road Construction',
            project_work_status='delayed'
        )
        ProjectWorks.objects.create(
            project_work_id='WORK-012',
            project=self.project_4,
            project_work_name='Signage',
            project_work_status='paused'
        )
        
        # Base URL
        self.base_url = '/api/project-management/dashboard/'
    
    def tearDown(self):
        """Clean up after tests"""
        ProjectWorks.objects.all().delete()
        Project.objects.all().delete()
        ProjectType.objects.all().delete()
        LocationModelSnapshot.objects.all().delete()
        CompanyModelSnapShot.objects.all().delete()
        FiscalYear.objects.all().delete()
        FiscalPeriod.objects.all().delete()
        User.objects.all().delete()
    
    # ==================== Get Company Dashboard Tests ====================
    
    def test_get_company_dashboard_success(self):
        """Test getting company dashboard successfully"""
        url = f"{self.base_url}get-company-dashboard/"
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check all required fields are present
        self.assertIn('total_projects', response.data)
        self.assertIn('total_project_value', response.data)
        self.assertIn('total_works', response.data)
        self.assertIn('works_by_status', response.data)
        self.assertIn('project_types_count', response.data)
    
    # def test_dashboard_total_projects_count(self):
    #     """Test that total projects count is correct"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data['total_projects'], 4)
    
    # def test_dashboard_total_project_value(self):
    #     """Test that total project value is calculated correctly"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     # Total: 5M + 10M + 2M + 15M = 32M
    #     expected_total = Decimal('32000000.00')
    #     actual_total = Decimal(response.data['total_project_value'])
    #     self.assertEqual(actual_total, expected_total)
    
    # def test_dashboard_total_works_count(self):
    #     """Test that total works count is correct"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data['total_works'], 12)
    
    # def test_dashboard_works_by_status_structure(self):
    #     """Test that works_by_status has correct structure"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     works_by_status = response.data['works_by_status']
        
    #     # Check all statuses are present
    #     expected_statuses = [
    #         'pending', 'planned', 'in_progress', 'paused', 
    #         'delayed', 'cancelled', 'completed', 'closed'
    #     ]
        
    #     for status_key in expected_statuses:
    #         self.assertIn(status_key, works_by_status)
    #         self.assertIn('label', works_by_status[status_key])
    #         self.assertIn('count', works_by_status[status_key])
    
    # def test_dashboard_works_by_status_counts(self):
    #     """Test that works by status counts are correct"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     works_by_status = response.data['works_by_status']
        
    #     # Verify counts based on test data
    #     self.assertEqual(works_by_status['pending']['count'], 2)  # WORK-001, WORK-008
    #     self.assertEqual(works_by_status['planned']['count'], 1)  # WORK-007
    #     self.assertEqual(works_by_status['in_progress']['count'], 3)  # WORK-002, WORK-005, WORK-010
    #     self.assertEqual(works_by_status['paused']['count'], 1)  # WORK-012
    #     self.assertEqual(works_by_status['delayed']['count'], 1)  # WORK-011
    #     self.assertEqual(works_by_status['cancelled']['count'], 0)  # None
    #     self.assertEqual(works_by_status['completed']['count'], 4)  # WORK-003, WORK-004, WORK-006, WORK-009
    #     self.assertEqual(works_by_status['closed']['count'], 0)  # None
    
    # def test_dashboard_project_types_count(self):
    #     """Test that project types count is correct"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data['project_types_count'], 3)
    
    # def test_dashboard_unauthenticated(self):
    #     """Test getting dashboard without authentication"""
    #     self.client.force_authenticate(user=None)
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    # def test_dashboard_empty_company(self):
    #     """Test dashboard with no projects or works"""
    #     # Delete all projects and works
    #     ProjectWorks.objects.all().delete()
    #     Project.objects.all().delete()
    #     ProjectType.objects.all().delete()
        
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data['total_projects'], 0)
    #     self.assertEqual(response.data['total_works'], 0)
    #     self.assertEqual(response.data['total_project_value'], '0')
    #     self.assertEqual(response.data['project_types_count'], 0)
        
    #     # All status counts should be 0
    #     for status_data in response.data['works_by_status'].values():
    #         self.assertEqual(status_data['count'], 0)
    
    # def test_dashboard_with_one_project(self):
    #     """Test dashboard with only one project"""
    #     # Delete all but one project
    #     Project.objects.exclude(project_code='PROJ-001').delete()
        
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data['total_projects'], 1)
    #     self.assertEqual(response.data['total_project_value'], '5000000.00')
    #     # PROJ-001 has 3 works
    #     self.assertEqual(response.data['total_works'], 3)
    
    # def test_dashboard_consistency(self):
    #     """Test that dashboard data is consistent across multiple calls"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # Call dashboard multiple times
    #     response1 = self.client.get(url)
    #     response2 = self.client.get(url)
    #     response3 = self.client.get(url)
        
    #     # All should return same data
    #     self.assertEqual(response1.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response2.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response3.status_code, status.HTTP_200_OK)
        
    #     self.assertEqual(response1.data, response2.data)
    #     self.assertEqual(response2.data, response3.data)
    
    # def test_dashboard_after_adding_project(self):
    #     """Test dashboard updates after adding a new project"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # Get initial dashboard
    #     response1 = self.client.get(url)
    #     initial_count = response1.data['total_projects']
    #     initial_value = Decimal(response1.data['total_project_value'])
        
    #     # Add a new project
    #     new_project = Project.objects.create(
    #         project_code='NEW-001',
    #         project_type=self.project_type_1,
    #         project_name='New Project',
    #         project_value=Decimal('3000000.00')
    #     )
        
    #     # Get updated dashboard
    #     response2 = self.client.get(url)
        
    #     self.assertEqual(response2.data['total_projects'], initial_count + 1)
    #     self.assertEqual(
    #         Decimal(response2.data['total_project_value']),
    #         initial_value + Decimal('3000000.00')
    #     )
    
    # def test_dashboard_after_adding_work(self):
    #     """Test dashboard updates after adding a new work"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # Get initial dashboard
    #     response1 = self.client.get(url)
    #     initial_works_count = response1.data['total_works']
    #     initial_pending_count = response1.data['works_by_status']['pending']['count']
        
    #     # Add a new work
    #     ProjectWorks.objects.create(
    #         project_work_id='NEW-WORK-001',
    #         project=self.project_1,
    #         project_work_name='New Work',
    #         project_work_status='pending'
    #     )
        
    #     # Get updated dashboard
    #     response2 = self.client.get(url)
        
    #     self.assertEqual(response2.data['total_works'], initial_works_count + 1)
    #     self.assertEqual(
    #         response2.data['works_by_status']['pending']['count'],
    #         initial_pending_count + 1
    #     )
    
    # def test_dashboard_after_status_change(self):
    #     """Test dashboard updates after changing work status"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # Get initial dashboard
    #     response1 = self.client.get(url)
    #     initial_pending = response1.data['works_by_status']['pending']['count']
    #     initial_completed = response1.data['works_by_status']['completed']['count']
        
    #     # Change a work from pending to completed
    #     work = ProjectWorks.objects.get(project_work_id='WORK-001')
    #     work.project_work_status = 'completed'
    #     work.save()
        
    #     # Get updated dashboard
    #     response2 = self.client.get(url)
        
    #     self.assertEqual(
    #         response2.data['works_by_status']['pending']['count'],
    #         initial_pending - 1
    #     )
    #     self.assertEqual(
    #         response2.data['works_by_status']['completed']['count'],
    #         initial_completed + 1
    #     )
    
    # def test_dashboard_after_deleting_project(self):
    #     """Test dashboard updates after deleting a project"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # Get initial dashboard
    #     response1 = self.client.get(url)
    #     initial_count = response1.data['total_projects']
    #     initial_value = Decimal(response1.data['total_project_value'])
    #     initial_works = response1.data['total_works']
        
    #     # Delete a project (PROJ-001 has 3 works and 5M value)
    #     project_value = self.project_1.project_value
    #     project_works_count = self.project_1.works.count()
    #     self.project_1.delete()
        
    #     # Get updated dashboard
    #     response2 = self.client.get(url)
        
    #     self.assertEqual(response2.data['total_projects'], initial_count - 1)
    #     self.assertEqual(
    #         Decimal(response2.data['total_project_value']),
    #         initial_value - project_value
    #     )
    #     self.assertEqual(response2.data['total_works'], initial_works - project_works_count)
    
    # def test_dashboard_status_labels(self):
    #     """Test that status labels are human-readable"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     works_by_status = response.data['works_by_status']
        
    #     # Verify labels are human-readable
    #     self.assertEqual(works_by_status['pending']['label'], 'Pending')
    #     self.assertEqual(works_by_status['planned']['label'], 'Planned')
    #     self.assertEqual(works_by_status['in_progress']['label'], 'In Progress')
    #     self.assertEqual(works_by_status['paused']['label'], 'Paused')
    #     self.assertEqual(works_by_status['delayed']['label'], 'Delayed')
    #     self.assertEqual(works_by_status['cancelled']['label'], 'Cancelled')
    #     self.assertEqual(works_by_status['completed']['label'], 'Completed')
    #     self.assertEqual(works_by_status['closed']['label'], 'Closed')
    
    # def test_dashboard_decimal_precision(self):
    #     """Test that project value maintains proper decimal precision"""
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     # Value should be a string with proper decimal format
    #     total_value = response.data['total_project_value']
    #     self.assertIsInstance(total_value, str)
        
    #     # Should be able to convert back to Decimal
    #     decimal_value = Decimal(total_value)
    #     self.assertIsInstance(decimal_value, Decimal)
    
    # def test_dashboard_performance_with_many_projects(self):
    #     """Test dashboard performance with many projects and works"""
    #     # Create additional projects and works
    #     for i in range(10):
    #         project = Project.objects.create(
    #             project_code=f'PERF-{i:03d}',
    #             project_type=self.project_type_1,
    #             project_name=f'Performance Test Project {i}',
    #             project_value=Decimal('1000000.00')
    #         )
            
    #         # Add multiple works to each project
    #         for j in range(5):
    #             ProjectWorks.objects.create(
    #                 project_work_id=f'PERF-WORK-{i:03d}-{j:03d}',
    #                 project=project,
    #                 project_work_name=f'Work {j}',
    #                 project_work_status='pending'
    #             )
        
    #     url = f"{self.base_url}get-company-dashboard/"
    #     response = self.client.get(url)
        
    #     # Should still return successfully
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
        
    #     # Verify counts include new data
    #     self.assertGreaterEqual(response.data['total_projects'], 14)  # 4 original + 10 new
    #     self.assertGreaterEqual(response.data['total_works'], 62)  # 12 original + 50 new
    
    # # ==================== Edge Cases ====================
    
    # def test_dashboard_with_null_project_values(self):
    #     """Test dashboard handles projects with unusual values correctly"""
    #     # This test depends on your model constraints
    #     # If project_value is required and cannot be null, this test may not apply
    #     pass
    
    # def test_dashboard_method_not_allowed(self):
    #     """Test that only GET method is allowed"""
    #     url = f"{self.base_url}get-company-dashboard/"
        
    #     # POST should not be allowed
    #     response = self.client.post(url, {})
    #     self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        
    #     # PUT should not be allowed
    #     response = self.client.put(url, {})
    #     self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        
    #     # DELETE should not be allowed
    #     response = self.client.delete(url)
    #     self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)