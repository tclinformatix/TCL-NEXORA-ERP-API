"""
Tests for Phase 8 · Part 4 — domain cockpits + widget drill-down.

Cockpits slice the assembled bundle by domain; the widget dispatcher maps a
widget_code to a registry slice. Shared filter contract: scope_level + scope_ref.
"""
from datetime import date
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ForecastSnapshot, ProjectBudget, BudgetVersion,
)
from .base import PlanningAPITestBase


class CockpitAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-C1', project_type=self.pt, project_location=self.location_01,
            project_name='Cockpit Tower')
        sched = ProjectSchedule.objects.create(
            project=self.project, title='S', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01)
        ForecastSnapshot.objects.create(
            schedule=sched, snapshot_date=date(2026, 6, 1),
            schedule_performance_index=Decimal('0.9000'), created_by=self.employee_01)
        budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='B', status='active')
        BudgetVersion.objects.create(budget=budget, version_no=1, is_baseline=True,
                                     total_planned_cost=Decimal('500000.000'))

    def _q(self):
        return {'scope_level': 'project', 'scope_ref': 'PROJ-C1'}

    def test_financial_cockpit(self):
        url = reverse('project_management:pf-dashboard-financial')
        r = self.client.get(url, self._q())
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertIn('cost', r.data['kpis'])
        self.assertIn('cash', r.data['kpis'])
        self.assertEqual(r.data['kpis']['cost']['bac'], '500000.000')
        self.assertNotIn('risk', r.data['kpis'])

    def test_risk_quality_cockpit(self):
        url = reverse('project_management:pf-dashboard-risk-quality')
        r = self.client.get(url, self._q())
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(set(r.data['kpis'].keys()), {'risk', 'quality'})

    def test_resource_and_forecast_cockpits(self):
        for name in ('pf-dashboard-resource-load', 'pf-dashboard-forecast'):
            r = self.client.get(reverse(f'project_management:{name}'), self._q())
            self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)

    def test_widget_dispatch(self):
        url = reverse('project_management:pf-dashboard-widget', args=['spi'])
        r = self.client.get(url, self._q())
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['section'], 'schedule')
        self.assertEqual(r.data['data']['spi'], '0.9000')

    def test_widget_unknown_400(self):
        url = reverse('project_management:pf-dashboard-widget', args=['nope'])
        r = self.client.get(url, self._q())
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_scope_ref_required(self):
        url = reverse('project_management:pf-dashboard-financial')
        r = self.client.get(url, {'scope_level': 'project'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
