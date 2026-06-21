"""
Phase 2 · Part 1 — Resource core API + HRM sync tests.

Covers: Resource CRUD + register-from-source, Team + members, Skill catalogue,
per-resource skill matrix + rates, and the HRM skills/pay-rate sync consumers.
"""
from unittest.mock import patch, MagicMock
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import (
    Resource, Team, TeamMember, Skill, ResourceSkill, ResourceRate,
)
from .base import PlanningAPITestBase


class ResourceMasterAPITestCase(PlanningAPITestBase):

    def _create_resource(self, **overrides):
        url = reverse('project_management:resource-planning-resource-create-resource')
        payload = {
            'company': str(self.company_01.id),
            'resource_type': 'machine',
            'name': 'Excavator A',
            'status': 'active',
            'capacity_per_day': '8.000',
        }
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def test_create_resource_autogenerates_code(self):
        resp = self._create_resource()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('RES-'))
        self.assertEqual(Resource.objects.count(), 1)

    def test_personnel_requires_employee(self):
        resp = self._create_resource(resource_type='personnel', name='Worker')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_from_source_employee(self):
        url = reverse('project_management:resource-planning-resource-register-from-source')
        resp = self.client.post(url, {
            'company': str(self.company_01.id),
            'resource_type': 'personnel',
            'reference_source': 'snapshot_employee',
            'reference_id': 'EMP-001',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['name'], 'Alice Planner')
        self.assertEqual(str(resp.data['employee']), 'EMP-001')

        # De-duplicates on the same source pointer.
        resp2 = self.client.post(url, {
            'company': str(self.company_01.id), 'resource_type': 'personnel',
            'reference_source': 'snapshot_employee', 'reference_id': 'EMP-001',
        }, format='json')
        self.assertEqual(resp2.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_and_filter_resources(self):
        self._create_resource(name='Excavator A', resource_type='machine')
        self._create_resource(name='Pickup Truck', resource_type='vehicle')
        url = reverse('project_management:resource-planning-resource-fetch-resources')
        resp = self.client.get(url, {'company_id': str(self.company_01.id), 'resource_type': 'vehicle'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['count'], 1)


class TeamAPITestCase(PlanningAPITestBase):

    def _resource(self):
        return Resource.objects.create(company=self.company_01, resource_type='machine', name='Crane', code='RES-0001')

    def test_team_create_and_add_member(self):
        create = reverse('project_management:resource-planning-team-create-team')
        resp = self.client.post(create, {'company': str(self.company_01.id), 'name': 'Civil Crew'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('TEAM-'))
        team_id = resp.data['id']

        resource = self._resource()
        add = reverse('project_management:resource-planning-team-add-member', kwargs={'pk': team_id})
        resp = self.client.post(add, {'resource': str(resource.id), 'role_in_team': 'operator'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(TeamMember.objects.filter(team_id=team_id).count(), 1)

        # Duplicate membership blocked.
        resp = self.client.post(add, {'resource': str(resource.id)}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class SkillAndRateAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.resource = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Alice Planner',
            code='RES-0001', employee=self.employee_01, reference_source='snapshot_employee',
            reference_id='EMP-001',
        )

    def _create_skill(self):
        url = reverse('project_management:resource-planning-skill-create-skill')
        return self.client.post(url, {'company': str(self.company_01.id), 'name': 'Welding'}, format='json')

    def test_skill_catalogue_autocode(self):
        resp = self._create_skill()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('SKL-'))

    def test_add_skill_to_resource_and_matrix(self):
        skill_id = self._create_skill().data['id']
        add = reverse('project_management:resource-planning-resource-add-skill', kwargs={'pk': str(self.resource.id)})
        resp = self.client.post(add, {'skill': skill_id, 'proficiency': 'advanced', 'proficiency_score': 4}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(ResourceSkill.objects.count(), 1)

        matrix = reverse('project_management:resource-planning-resource-skill-matrix')
        resp = self.client.get(matrix, {'company_id': str(self.company_01.id)})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['count'], 1)
        self.assertEqual(len(resp.data['matrix'][0]['skills']), 1)

    def test_add_and_view_rate(self):
        add = reverse('project_management:resource-planning-resource-add-rate', kwargs={'pk': str(self.resource.id)})
        resp = self.client.post(add, {
            'rate_type': 'standard', 'hourly_rate': '500.000', 'cost_basis': 'hourly',
            'effective_from': '2026-01-01',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(ResourceRate.objects.count(), 1)

        view = reverse('project_management:resource-planning-resource-get-rates', kwargs={'pk': str(self.resource.id)})
        resp = self.client.get(view)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data), 1)


class HRMResourceSyncTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.resource = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Alice Planner',
            code='RES-0001', employee=self.employee_01, reference_source='snapshot_employee',
            reference_id='EMP-001',
        )

    def _mock_response(self, data):
        resp = MagicMock()
        resp.json.return_value = {'data': data}
        return resp

    def test_sync_skills_creates_resource_skill_and_auditlog(self):
        from sync_consumer.services import SyncService
        from audit.models import SyncAuditLog

        svc = SyncService()
        svc.client = MagicMock()
        svc.client.get.return_value = self._mock_response([
            {'employee_id': 'EMP-001', 'company_id': 1, 'skill_code': 'WELD',
             'skill_name': 'Welding', 'skill_category': 'Trade', 'proficiency': 'expert',
             'proficiency_score': 5, 'certified': True, 'certified_until': None},
            {'employee_id': 'EMP-UNKNOWN', 'company_id': 1, 'skill_code': 'X', 'skill_name': 'X'},
        ])
        stats = svc.sync_skills(triggered_by='manual')

        self.assertEqual(stats['created'], 1)
        self.assertEqual(stats['failed'], 0)
        rs = ResourceSkill.objects.get(resource=self.resource)
        self.assertEqual(rs.source, 'hrm')
        self.assertEqual(rs.skill.code, 'WELD')
        self.assertTrue(SyncAuditLog.objects.filter(entity_type='skill').exists())

    def test_sync_pay_rates_creates_rate(self):
        from sync_consumer.services import SyncService

        svc = SyncService()
        svc.client = MagicMock()
        svc.client.get.return_value = self._mock_response([
            {'employee_id': 'EMP-001', 'company_id': 1, 'base_salary': '50000',
             'custom_hourly_rate': '350.00', 'effective_from': '2026-01-01', 'effective_to': None},
        ])
        stats = svc.sync_pay_rates(triggered_by='manual')

        self.assertEqual(stats['created'], 1)
        rate = ResourceRate.objects.get(resource=self.resource, source='hrm_payroll')
        self.assertEqual(rate.rate_type, 'standard')
        self.assertEqual(str(rate.hourly_rate), '350.000')
