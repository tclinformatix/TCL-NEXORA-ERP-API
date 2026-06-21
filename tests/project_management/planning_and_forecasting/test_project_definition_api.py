"""API tests for Project Definition: Portfolio, Program (attach/detach), reference data, planning profile."""
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Portfolio, Program, ProgramProject, ProjectPlanningProfile,
)
from .base import PlanningAPITestBase


class PortfolioProgramAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-001', project_type=self.project_type,
            project_location=self.location_01, project_name='Office Tower',
        )
        self.project_2 = Project.objects.create(
            project_code='PROJ-002', project_type=self.project_type,
            project_location=self.location_01, project_name='Bridge',
        )

    # ---------- Portfolio ----------
    def _create_portfolio(self, code=None):
        url = reverse('project_management:planning-portfolio-create-portfolio')
        payload = {'company': str(self.company_01.id), 'name': 'Infra Portfolio',
                   'owner': self.employee_01.pk, 'status': 'active', 'created_by': self.employee_01.pk}
        if code:
            payload['code'] = code
        return self.client.post(url, payload, format='json')

    def test_create_portfolio_autogenerates_code(self):
        resp = self._create_portfolio()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('PF-'))
        self.assertEqual(Portfolio.objects.count(), 1)

    def test_portfolio_health_rollup(self):
        p_resp = self._create_portfolio()
        portfolio_id = p_resp.data['id']
        url = reverse('project_management:planning-portfolio-get-health', kwargs={'pk': portfolio_id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('composite_health', resp.data)
        self.assertIn('rag_breakdown', resp.data)

    # ---------- Program + attach/detach ----------
    def _create_program(self, portfolio_id=None):
        url = reverse('project_management:planning-program-create-program')
        payload = {'company': str(self.company_01.id), 'name': 'Roads Program',
                   'manager': self.employee_01.pk, 'status': 'active', 'created_by': self.employee_01.pk}
        if portfolio_id:
            payload['portfolio'] = portfolio_id
        return self.client.post(url, payload, format='json')

    def test_create_program_and_attach_project(self):
        prog_resp = self._create_program()
        self.assertEqual(prog_resp.status_code, status.HTTP_201_CREATED, prog_resp.data)
        program_id = prog_resp.data['id']

        attach_url = reverse('project_management:planning-program-attach-project', kwargs={'pk': program_id})
        resp = self.client.post(attach_url, {'project_code': 'PROJ-001'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(ProgramProject.objects.filter(program_id=program_id).count(), 1)

    def test_project_cannot_join_two_programs(self):
        prog1 = self._create_program().data['id']
        prog2 = self._create_program().data['id']
        attach1 = reverse('project_management:planning-program-attach-project', kwargs={'pk': prog1})
        self.client.post(attach1, {'project_code': 'PROJ-001'}, format='json')
        attach2 = reverse('project_management:planning-program-attach-project', kwargs={'pk': prog2})
        resp = self.client.post(attach2, {'project_code': 'PROJ-001'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_detach_project(self):
        program_id = self._create_program().data['id']
        attach_url = reverse('project_management:planning-program-attach-project', kwargs={'pk': program_id})
        self.client.post(attach_url, {'project_code': 'PROJ-002'}, format='json')
        detach_url = reverse('project_management:planning-program-detach-project', kwargs={'pk': program_id})
        resp = self.client.post(detach_url, {'project_code': 'PROJ-002'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(ProgramProject.objects.filter(program_id=program_id).count(), 0)

    def test_program_under_portfolio(self):
        portfolio_id = self._create_portfolio().data['id']
        prog_resp = self._create_program(portfolio_id=portfolio_id)
        self.assertEqual(prog_resp.status_code, status.HTTP_201_CREATED, prog_resp.data)
        self.assertEqual(str(prog_resp.data['portfolio']), str(portfolio_id))

    def test_delete_program_with_projects_blocked(self):
        program_id = self._create_program().data['id']
        attach_url = reverse('project_management:planning-program-attach-project', kwargs={'pk': program_id})
        self.client.post(attach_url, {'project_code': 'PROJ-001'}, format='json')
        del_url = reverse('project_management:planning-program-delete-program', kwargs={'pk': program_id})
        resp = self.client.delete(del_url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class ReferenceDataAndProfileTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-100', project_type=self.project_type,
            project_location=self.location_01, project_name='Data Center',
        )

    def test_create_business_unit_autocode(self):
        url = reverse('project_management:planning-business-unit-create-business-unit')
        resp = self.client.post(url, {'company': str(self.company_01.id), 'name': 'Civil Division'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('BU-'))

    def test_create_strategic_goal(self):
        url = reverse('project_management:planning-strategic-goal-create-strategic-goal')
        resp = self.client.post(url, {
            'company': str(self.company_01.id), 'title': 'Reduce delivery time',
            'target_metric': 'days', 'target_value': '30.000', 'status': 'active',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

    def test_set_planning_profile_upsert(self):
        url = reverse('project_management:planning-project-profile-set-planning-profile', kwargs={'pk': 'PROJ-100'})
        resp = self.client.post(url, {'priority': 'high', 'health': 'amber'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(ProjectPlanningProfile.objects.filter(project=self.project).count(), 1)

        # Second call updates the same profile (no duplicate).
        resp2 = self.client.post(url, {'priority': 'critical'}, format='json')
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(ProjectPlanningProfile.objects.filter(project=self.project).count(), 1)
        self.assertEqual(resp2.data['priority'], 'critical')

    def test_align_and_unalign_goal(self):
        goal_url = reverse('project_management:planning-strategic-goal-create-strategic-goal')
        goal_resp = self.client.post(goal_url, {'company': str(self.company_01.id), 'title': 'Sustainability'}, format='json')
        goal_id = goal_resp.data['id']

        align_url = reverse('project_management:planning-project-profile-align-goal', kwargs={'pk': 'PROJ-100'})
        resp = self.client.post(align_url, {'strategic_goal': goal_id, 'contribution_weight': '25.00'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

        unalign_url = reverse('project_management:planning-project-profile-unalign-goal',
                              kwargs={'pk': 'PROJ-100', 'goal_id': goal_id})
        resp = self.client.post(unalign_url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
