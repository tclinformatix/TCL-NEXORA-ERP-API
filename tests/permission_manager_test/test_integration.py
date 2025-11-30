# """
# Integration Tests for Permission System

# Tests cover:
# - End-to-end permission flows
# - Integration with authentication
# - Real-world business scenarios
# - Multi-component interactions
# - Cache behavior
# - Fallback mechanisms
# """

# from unittest.mock import patch, MagicMock
# from django.test import TestCase, RequestFactory, Client
# from django.core.cache import cache
# from rest_framework.test import APITestCase, APIRequestFactory
# from rest_framework import viewsets, status
# from rest_framework.decorators import action
# from rest_framework.response import Response
# import time

# from permission_manager import (
#     require_hrm_permission,
#     HRMFeaturePermission,
#     has_permission,
#     get_user_permissions,
#     require_all_permissions
# )
# from permission_manager.client import HRMPermissionClient
# from authentication.models import ERPUser
# from authentication.permissions import IsAuthenticated

# class PermissionIntegrationTestCase(TestCase):
#     """Integration tests for complete permission flows"""
    
#     def setUp(self):
#         """Set up test fixtures"""
#         cache.clear()
#         self.factory = RequestFactory()
        
#         self.user_data = {
#             'user_id': 123,
#             'username': 'john.doe',
#             'email': 'john@company.com',
#             'employee_id': 123,
#             'is_authenticated': True,
#             'company_id': 1,

#         }
#         self.user = ERPUser(self.user_data)
        
#         self.manager_data = {
#             'user_id': 456,
#             'username': 'jane.manager',
#             'email': 'jane@company.com',
#             'employee_id': 'MGR001',
#             'is_authenticated': True,
#             'company_id': 2,

#         }
#         self.manager = ERPUser(self.manager_data)
    
#     def tearDown(self):
#         """Clean up after tests"""
#         cache.clear()
    
#     # ========================================================================
#     # End-to-End Permission Flow Tests
#     # ========================================================================
    
#     def test_complete_permission_check_flow(self):
#         """
#         Test complete flow: Request → Authentication → Permission Check → Response
#         """
#         @require_hrm_permission('Projects', 'create')
#         def create_project(request):
#             return {'success': True, 'project_id': 123}
        
#         request = self.factory.post('/projects/create/', {
#             'name': 'New Building',
#             'company_id': 5
#         })
#         request.user = self.user
        
#         # Mock HRM response
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             response = create_project(request)
            
#             self.assertEqual(response['success'], True)
#             self.assertEqual(response['project_id'], 123)
    
#     def test_permission_denied_returns_403(self):
#         """
#         Test that permission denial returns proper 403 response
#         """
#         @require_hrm_permission('Projects', 'delete')
#         def delete_project(request, project_id):
#             return {'success': True}
        
#         request = self.factory.delete('/projects/123/')
#         request.user = self.user
#         import json
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=False):
#             response = delete_project(request, project_id=123)
            
#             self.assertEqual(response.status_code, 403)
#             data = json.loads(response.content.decode('utf-8'))
#             self.assertEqual(data['code'], 'PERMISSION_DENIED')
    
#     # ========================================================================
#     # Real Business Scenario Tests
#     # ========================================================================
    
#     def test_scenario_project_lifecycle_workflow(self):
#         """
#         Scenario: Complete project lifecycle with different permission levels
        
#         1. Junior user creates project (has create permission)
#         2. Manager approves project (has approve permission)
#         3. Junior user tries to approve (denied)
#         4. Manager deletes project (has delete permission)
#         5. Junior user tries to delete (denied)
#         """
        
#         # 1. Junior user creates project
#         @require_hrm_permission('Projects', 'create')
#         def create_project(request):
#             return {'project_id': 1, 'status': 'draft'}
        
#         request = self.factory.post('/projects/')
#         request.user = self.user  # Junior user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = create_project(request)
#             self.assertEqual(result['project_id'], 1)
        
#         # 2. Manager approves project
#         @require_hrm_permission('Projects', 'approve')
#         def approve_project(request, project_id):
#             return {'project_id': project_id, 'status': 'approved'}
        
#         request = self.factory.post(f'/projects/1/approve/')
#         request.user = self.manager
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = approve_project(request, project_id=1)
#             self.assertEqual(result['status'], 'approved')
        
#         # 3. Junior user tries to approve (should fail)
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=False):
#             result = approve_project(request, project_id=1)
#             self.assertEqual(result.status_code, 403)
        
#         # 4. Manager deletes project
#         @require_hrm_permission('Projects', 'delete')
#         def delete_project(request, project_id):
#             return {'success': True}
        
#         request.user = self.manager
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = delete_project(request, project_id=1)
#             self.assertEqual(result['success'], True)
    
#     def test_scenario_invoice_approval_chain(self):
#         """
#         Scenario: Invoice approval workflow
        
#         1. Accountant creates invoice
#         2. Accountant submits for approval
#         3. Manager reviews invoice (view permission)
#         4. Manager approves invoice (approve permission)
#         5. Finance exports approved invoices (export permission)
#         """
        
#         # Mock invoice data
#         invoice_data = {
#             'id': 100,
#             'amount': 50000,
#             'status': 'draft'
#         }
        
#         # 1 & 2: Accountant creates and submits invoice
#         @require_hrm_permission('Invoices', 'create')
#         def create_invoice(request):
#             invoice_data['status'] = 'pending_approval'
#             return invoice_data
        
#         request = self.factory.post('/invoices/')
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = create_invoice(request)
#             self.assertEqual(result['status'], 'pending_approval')
        
#         # 3: Manager reviews invoice
#         @require_hrm_permission('Invoices', 'view')
#         def view_invoice(request, invoice_id):
#             return invoice_data
        
#         request = self.factory.get(f'/invoices/{invoice_data["id"]}/')
#         request.user = self.manager
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = view_invoice(request, invoice_id=invoice_data['id'])
#             self.assertEqual(result['id'], 100)
        
#         # 4: Manager approves invoice
#         @require_hrm_permission('Invoices', 'approve')
#         def approve_invoice(request, invoice_id):
#             invoice_data['status'] = 'approved'
#             invoice_data['approved_by'] = request.user.username
#             return invoice_data
        
#         request = self.factory.post(f'/invoices/{invoice_data["id"]}/approve/')
#         request.user = self.manager
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = approve_invoice(request, invoice_id=invoice_data['id'])
#             self.assertEqual(result['status'], 'approved')
#             self.assertEqual(result['approved_by'], 'jane.manager')
    
#     def test_scenario_multi_tenant_company_segregation(self):
#         """
#         Scenario: Multi-tenant system with company-based access control
        
#         1. User A has access to Company 1 and 2
#         2. User B has access to Company 2 and 3
#         3. User A can view projects from Company 1 and 2 only
#         4. User B can view projects from Company 2 and 3 only
#         5. User A cannot view Company 3 projects
#         """
#         from django.http import JsonResponse
#         import json
        
#         @require_hrm_permission('Projects', 'View', company_field='company_id')
#         def view_company_projects(request):
#             company_id = request.GET.get('company_id')
#             return JsonResponse({
#                 'company_id': company_id,
#                 'projects': f'Projects for company {company_id}'
#             })
#         # User A views Company 1 (allowed)
#         def mock_check_company_1(user_id, feature, action, company_id=None, **kwargs):
#             return user_id == 123 and company_id in ['1', '2']
        
#         request = self.factory.get('/projects/?company_id=1')
#         request.user = self.user  # User A
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', side_effect=mock_check_company_1):
#             print(f"Hitting the function...")
#             result = view_company_projects(request)
#             data = json.loads(result.content)
#             self.assertEqual(data['company_id'], '1')
        
#         # User A tries to view Company 3 (denied)
#         request = self.factory.get('/projects/?company_id=3')
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', side_effect=mock_check_company_1):
#             result = view_company_projects(request)
#             data = json.loads(result.content)
#             print(data)
#             self.assertEqual(result.status_code, 403)
    
#     def test_scenario_financial_reporting_multiple_permissions(self):
#         """
#         Scenario: Financial report requires multiple permissions
        
#         User needs:
#         - Projects.view (to see project data)
#         - Financial.view (to see financial data)
#         - Reports.generate (to generate reports)
#         """
        
#         @require_all_permissions([
#             ('Projects', 'view'),
#             ('Financial', 'view'),
#             ('Reports', 'generate')
#         ])
#         def generate_financial_report(request):
#             return {
#                 'report': 'Project Financial Analysis',
#                 'total_budget': 1000000,
#                 'total_spent': 750000
#             }
        
#         request = self.factory.get('/reports/financial/')
#         request.user = self.user
        
#         # User has all three permissions
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = generate_financial_report(request)
#             self.assertEqual(result['report'], 'Project Financial Analysis')
        
#         # User missing one permission
#         def mock_missing_permission(user_id, feature, action, **kwargs):
#             return not (feature == 'Reports' and action == 'generate')
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', side_effect=mock_missing_permission):
#             result = generate_financial_report(request)
#             self.assertEqual(result.status_code, 403)
    
#     # ========================================================================
#     # Cache Integration Tests
#     # ========================================================================
    
#     def test_cache_integration_reduces_hrm_calls(self):
#         """
#         Test that caching reduces calls to HRM service
#         """
#         mock_hrm_response = MagicMock()
#         mock_hrm_response.status_code = 200
#         mock_hrm_response.json.return_value = {'has_permission': True}
        
#         with patch('requests.post', return_value=mock_hrm_response) as mock_post:
#             # First call - should hit HRM
#             result1 = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1
#             )
            
#             # Second call - should use cache
#             result2 = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1

#             )
            
#             # Third call - should use cache
#             result3 = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1

#             )
            
#             # Should only make one network call
#             self.assertEqual(mock_post.call_count, 1)
#             self.assertTrue(result1)
#             self.assertTrue(result2)
#             self.assertTrue(result3)
    
#     def test_fallback_cache_used_when_hrm_unavailable(self):
#         """
#         Test that fallback cache is used when HRM service is down
#         """
#         # Set up fallback cache
#         cache_key = HRMPermissionClient._get_cache_key(
#             HRMPermissionClient.CACHE_PREFIX_FEATURE_CHECK,
#             123, 'Projects', 'view', '1', ''
#         )
#         cache.set(f"{cache_key}:fallback", True, 3600)
        
#         # HRM service is down
#         import requests
#         with patch('requests.post', side_effect=requests.ConnectionError):
#             result = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1
#             )
            
#             # Should use fallback cache and allow access
#             self.assertTrue(result)
    
#     def test_different_permissions_cached_separately(self):
#         """
#         Test that different permissions are cached with different keys
#         """
#         mock_response_view = MagicMock()
#         mock_response_view.status_code = 200
#         mock_response_view.json.return_value = {'has_permission': True}
        
#         mock_response_delete = MagicMock()
#         mock_response_delete.status_code = 200
#         mock_response_delete.json.return_value = {'has_permission': False}
        
#         def mock_post_side_effect(url, **kwargs):
#             data = kwargs['data']
#             if 'view' in data:
#                 return mock_response_view
#             else:
#                 return mock_response_delete
        
#         with patch('requests.post', side_effect=mock_post_side_effect):
#             # Check view permission
#             has_view = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1
#             )
            
#             # Check delete permission
#             has_delete = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='delete',
#                 use_cache=False,  # Force new check
#                 company_id=1
#             )
            
#             self.assertTrue(has_view)
#             self.assertFalse(has_delete)
    
#     # ========================================================================
#     # DRF Integration Tests
#     # ========================================================================
    
#     def test_drf_viewset_integration(self):
#         """
#         Test complete DRF ViewSet with HRM permissions
#         """
        
#         class ProjectViewSet(viewsets.ViewSet):
#             permission_classes = [IsAuthenticated, HRMFeaturePermission]
#             hrm_feature = 'Projects'
            
#             def list(self, request):
#                 return Response({'results': []})
            
#             def create(self, request):
#                 return Response({'id': 1, 'name': request.data.get('name')})
            
#             @action(detail=True, methods=['POST'])
#             def approve(self, request, pk=None):
#                 return Response({'id': pk, 'status': 'approved'})
        
#         factory = APIRequestFactory()
        
#         # Test list action (Projects.view)
#         viewset = ProjectViewSet.as_view({'get': 'list'})
#         request = factory.get('/api/projects/')
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             response = viewset(request)
#             self.assertEqual(response.status_code, 200)
        
#         # Test create action (Projects.create)
#         viewset = ProjectViewSet.as_view({'post': 'create'})
#         request = factory.post('/api/projects/', {'name': 'New Project'})
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             response = viewset(request)
#             self.assertEqual(response.status_code, 200)
    
#     # ========================================================================
#     # Error Handling Integration Tests
#     # ========================================================================
    
#     def test_graceful_degradation_when_hrm_slow(self):
#         """
#         Test system handles slow HRM responses gracefully
#         """
#         def slow_response(*args, **kwargs):
#             time.sleep(0.1)  # Simulate slow response
#             mock_resp = MagicMock()
#             mock_resp.status_code = 200
#             mock_resp.json.return_value = {'has_permission': True}
#             return mock_resp
        
#         with patch('requests.post', side_effect=slow_response):
#             start_time = time.time()
            
#             result = HRMPermissionClient.check_user_permission(
#                 user_id=123,
#                 feature='Projects',
#                 action='view',
#                 company_id=1
#             )
            
#             elapsed = time.time() - start_time
            
#             self.assertTrue(result)
#             # Should complete despite slow response
#             self.assertLess(elapsed, 1.0)
    
#     def test_concurrent_permission_checks(self):
#         """
#         Test multiple simultaneous permission checks
#         """
#         import threading
        
#         results = []
        
#         def check_permission():
#             result = has_permission(self.user, 'Projects', 'view')
#             results.append(result)
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             threads = []
#             for _ in range(10):
#                 thread = threading.Thread(target=check_permission)
#                 threads.append(thread)
#                 thread.start()
            
#             for thread in threads:
#                 thread.join()
            
#             # All checks should succeed
#             self.assertEqual(len(results), 10)
#             self.assertTrue(all(results))
    
#     # ========================================================================
#     # Real Application Flow Tests
#     # ========================================================================
    
#     def test_complete_project_creation_flow(self):
#         """
#         Test complete project creation flow from request to database
#         """
#         @require_hrm_permission('Projects', 'create', company_field='company_id')
#         def create_project_endpoint(request):
#             # Simulate project creation
#             project_data = {
#                 'id': 1,
#                 'name': request.POST.get('name'),
#                 'company_id': request.POST.get('company_id'),
#                 'created_by': request.user.username,
#                 'status': 'active'
#             }
            
#             # Check if user can also assign team members
#             if has_permission(request.user, 'Projects', 'assign_team'):
#                 project_data['can_assign_team'] = True
            
#             return project_data
        
#         request = self.factory.post('/projects/create/', {
#             'name': 'New Office Building',
#             'company_id': '5',
#             'description': 'Construction project'
#         })
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission') as mock_check:
#             # User has create permission
#             mock_check.return_value = True
            
#             result = create_project_endpoint(request)
            
#             self.assertEqual(result['name'], 'New Office Building')
#             self.assertEqual(result['created_by'], 'john.doe')
#             self.assertEqual(result['company_id'], '5')
    
#     def test_export_with_permission_check_and_logging(self):
#         """
#         Test export functionality with permission check and audit logging
#         """
#         from permission_manager import require_all_permissions
        
#         @require_all_permissions([
#             ('Projects', 'view'),
#             ('Projects', 'export')
#         ])
#         def export_projects(request):
#             # Simulate export
#             export_log = {
#                 'user': request.user.username,
#                 'action': 'export_projects',
#                 'timestamp': '2025-01-15 10:30:00',
#                 'records_exported': 150
#             }
            
#             return {
#                 'success': True,
#                 'file': 'projects_export_2025_01_15.xlsx',
#                 'log': export_log
#             }
        
#         request = self.factory.get('/projects/export/')
#         request.user = self.user
        
#         with patch('permission_manager.client.HRMPermissionClient.check_user_permission', return_value=True):
#             result = export_projects(request)
            
#             self.assertTrue(result['success'])
#             self.assertEqual(result['log']['user'], 'john.doe')
#             self.assertEqual(result['log']['records_exported'], 150)