"""
Tests for Phase 8 · Part 3 — program + portfolio roll-up.

Pure `rollup` (avg ratios / sum counts / merge risk lists) + the program/portfolio
assembly endpoints aggregating child project snapshots.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Portfolio, Program, ProgramProject, ProjectSchedule, ForecastSnapshot,
    DashboardKPISnapshot,
)
from project_management.planning_and_forecasting.engine_core.dashboard.rollup import rollup
from project_management.planning_and_forecasting.engine_core.dashboard.assemble import build_kpi_bundle
from .base import PlanningAPITestBase


class RollupEngineTests(SimpleTestCase):

    def test_sum_counts_avg_ratios(self):
        b1 = build_kpi_bundle({'schedule': {'spi': '0.8', 'milestones_hit': 2},
                               'quality': {'open_defects': 3}})
        b2 = build_kpi_bundle({'schedule': {'spi': '1.0', 'milestones_hit': 4},
                               'quality': {'open_defects': 1}})
        out = rollup([b1, b2])
        # spi averaged 0.9; milestones summed 6; defects summed 4
        self.assertEqual(out['schedule']['spi'], '0.9')
        self.assertEqual(out['schedule']['milestones_hit'], 6)
        self.assertEqual(out['quality']['open_defects'], 4)

    def test_empty_returns_shaped_bundle(self):
        out = rollup([])
        self.assertIn('schedule', out)
        self.assertIsNone(out['schedule']['spi'])

    def test_merge_top_risks(self):
        b1 = build_kpi_bundle({'risk': {'top_risks': [{'risk_ref': 'A', 'exposure': '100'}]}})
        b2 = build_kpi_bundle({'risk': {'top_risks': [{'risk_ref': 'B', 'exposure': '200'}]}})
        out = rollup([b1, b2])
        refs = [r['risk_ref'] for r in out['risk']['top_risks']]
        self.assertEqual(refs, ['B', 'A'])  # sorted by exposure desc


class RollupAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.portfolio = Portfolio.objects.create(
            company=self.company_01, name='Infra', code='PF-1', owner=self.employee_01)
        self.program = Program.objects.create(
            company=self.company_01, portfolio=self.portfolio, name='Roads', code='PG-1',
            manager=self.employee_01)
        self._make_project('PROJ-R1', spi='0.6000')   # red
        self._make_project('PROJ-R2', spi='0.99')     # green

    def _make_project(self, code, spi):
        project = Project.objects.create(
            project_code=code, project_type=self.pt, project_location=self.location_01,
            project_name=f'Proj {code}')
        ProgramProject.objects.create(program=self.program, project=project)
        sched = ProjectSchedule.objects.create(
            project=project, title='S', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01)
        ForecastSnapshot.objects.create(
            schedule=sched, snapshot_date=date(2026, 6, 1),
            schedule_performance_index=Decimal(spi), created_by=self.employee_01)
        return project

    def test_program_health_rolls_up_projects(self):
        url = reverse('project_management:pf-dashboard-program-health', args=[str(self.program.id)])
        r = self.client.get(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        # two project snapshots + one program snapshot persisted
        self.assertEqual(DashboardKPISnapshot.objects.filter(scope_level='project').count(), 2)
        self.assertEqual(DashboardKPISnapshot.objects.filter(scope_level='program').count(), 1)
        # one red child → composite red
        self.assertEqual(r.data['data']['health'], 'red')

    def test_portfolio_health_grid(self):
        url = reverse('project_management:pf-dashboard-portfolio-health')
        r = self.client.get(url, {'company_id': self.company_01.pk, 'portfolio': str(self.portfolio.id)})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(DashboardKPISnapshot.objects.filter(scope_level='portfolio').count(), 1)
        grid = r.data['grid']
        self.assertEqual(len(grid['programs']), 1)
        self.assertEqual(len(grid['projects']), 2)
        # project_count_by_health present in the bundle
        counts = r.data['data']['kpis']['portfolio']['project_count_by_health']
        self.assertEqual(counts['red'], 1)
        self.assertEqual(counts['green'], 1)

    def test_portfolio_health_list_all(self):
        url = reverse('project_management:pf-dashboard-portfolio-health')
        r = self.client.get(url, {'company_id': self.company_01.pk})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(len(r.data['portfolios']), 1)
