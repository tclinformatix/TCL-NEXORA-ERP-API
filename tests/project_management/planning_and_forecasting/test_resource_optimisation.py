"""
Phase 2 · Part 4 — Optimisation & recommendations tests.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from snapshot.models import EmployeeModelSnapshot
from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, Resource, ResourceRate, Skill, ResourceSkill,
    ResourceRecommendation, ResourceAssignment,
)
from project_management.planning_and_forecasting.engine_core.optimization.recommend import (
    CandidateDTO, recommend_resources,
)
from project_management.planning_and_forecasting.engine_core.optimization.leveling import level_resources
from .base import PlanningAPITestBase


class RecommendEngineTestCase(SimpleTestCase):

    def test_ranking_prefers_skill_availability_cost(self):
        c1 = CandidateDTO('r1', 'A', free_hours=Decimal('40'), required_hours=Decimal('40'),
                          skill_score=Decimal('1'), cost_rate=Decimal('100'), same_location=True)
        c2 = CandidateDTO('r2', 'B', free_hours=Decimal('8'), required_hours=Decimal('40'),
                          skill_score=Decimal('0.4'), cost_rate=Decimal('200'), same_location=False)
        ranked = recommend_resources([c1, c2])
        self.assertEqual(ranked[0].resource_id, 'r1')
        self.assertGreater(ranked[0].score, ranked[1].score)
        self.assertIn('skill_fit', ranked[0].rationale)

    def test_level_resources_flags_overload(self):
        load = {'r1': {date(2026, 6, 15): (Decimal('8'), Decimal('12')),
                       date(2026, 6, 16): (Decimal('8'), Decimal('4'))}}
        suggestions = level_resources(load)
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0].moveable_hours, Decimal('4'))
        self.assertEqual(suggestions[0].overloaded_days, ['2026-06-15'])
        self.assertEqual(suggestions[0].slack_days, ['2026-06-16'])


class RecommendationAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.employee_02 = EmployeeModelSnapshot.objects.create(
            employee_id='EMP-002', employee_full_name='Bob Builder',
            employee_status='active', company_reference_id='1')
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-O', project_type=self.project_type,
            project_location=self.location_01, project_name='Plant')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', created_by=self.employee_01,
            planning_start_date=date(2026, 6, 15), planning_end_date=date(2026, 6, 30))
        self.task = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Weld frame', sort_order=1,
            planned_start=date(2026, 6, 15), planned_end=date(2026, 6, 19), planned_duration_days=5)

        self.skill = Skill.objects.create(company=self.company_01, name='Welding', code='SKL-0001')
        self.r1 = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Alice Planner', code='RES-0001',
            employee=self.employee_01, reference_source='snapshot_employee', reference_id='EMP-001',
            capacity_per_day=Decimal('8.000'))
        self.r2 = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Bob Builder', code='RES-0002',
            employee=self.employee_02, reference_source='snapshot_employee', reference_id='EMP-002',
            capacity_per_day=Decimal('8.000'))
        ResourceSkill.objects.create(resource=self.r1, skill=self.skill, proficiency_score=5)
        ResourceSkill.objects.create(resource=self.r2, skill=self.skill, proficiency_score=2)
        ResourceRate.objects.create(resource=self.r1, rate_type='standard', hourly_rate=Decimal('100.000'),
                                    cost_basis='hourly', effective_from=date(2026, 1, 1))
        ResourceRate.objects.create(resource=self.r2, rate_type='standard', hourly_rate=Decimal('200.000'),
                                    cost_basis='hourly', effective_from=date(2026, 1, 1))

    def _generate(self):
        url = reverse('project_management:resource-planning-recommendation-generate')
        return self.client.post(url, {'company': str(self.company_01.id), 'task': str(self.task.id),
                                      'required_skill': str(self.skill.id), 'required_hours': '40'}, format='json')

    def test_generate_ranks_best_first(self):
        resp = self._generate()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(len(resp.data), 2)
        self.assertEqual(str(resp.data[0]['recommended_resource']), str(self.r1.id))
        self.assertGreater(Decimal(resp.data[0]['score']), Decimal(resp.data[1]['score']))
        self.assertEqual(ResourceRecommendation.objects.count(), 2)

    def test_accept_creates_assignment(self):
        self._generate()
        top = ResourceRecommendation.objects.filter(recommended_resource=self.r1).first()
        url = reverse('project_management:resource-planning-recommendation-accept', kwargs={'pk': str(top.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['recommendation']['status'], 'accepted')
        self.assertTrue(ResourceAssignment.objects.filter(task=self.task, resource=self.r1).exists())

    def test_dismiss(self):
        self._generate()
        rec = ResourceRecommendation.objects.filter(recommended_resource=self.r2).first()
        url = reverse('project_management:resource-planning-recommendation-dismiss', kwargs={'pk': str(rec.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(ResourceRecommendation.objects.get(pk=rec.id).status, 'dismissed')

    def test_regenerate_replaces_prior_suggestions(self):
        self._generate()
        self._generate()
        self.assertEqual(ResourceRecommendation.objects.filter(status='suggested').count(), 2)
