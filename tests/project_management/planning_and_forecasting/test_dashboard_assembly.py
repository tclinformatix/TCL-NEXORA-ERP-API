"""
Tests for Phase 8 · Part 2 — KPI assembly + project-scope snapshot.

Pure bundle shaping (`build_kpi_bundle`) + the `assemble_project` service reading
Phases 1-7 facts into a `DashboardKPISnapshot`, plus the cache-first read endpoints.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ForecastSnapshot, ProjectBudget, BudgetVersion, BudgetVariance,
    Risk, QualityKPISnapshot, DashboardKPISnapshot,
)
from project_management.planning_and_forecasting.engine_core.dashboard.assemble import (
    build_kpi_bundle, SECTION_KEYS,
)
from .base import PlanningAPITestBase


class KPIBundleEngineTests(SimpleTestCase):

    def test_bundle_has_all_sections_and_keys(self):
        bundle = build_kpi_bundle({'schedule': {'spi': '0.9'}, 'cost': {'cpi': '1.1'}})
        self.assertEqual(set(bundle.keys()), set(SECTION_KEYS.keys()))
        self.assertEqual(bundle['schedule']['spi'], '0.9')
        # missing keys present as None
        self.assertIsNone(bundle['schedule']['velocity'])
        self.assertIsNone(bundle['risk']['open_risk_exposure'])

    def test_unknown_keys_dropped(self):
        bundle = build_kpi_bundle({'schedule': {'spi': '1', 'bogus': 'x'}})
        self.assertNotIn('bogus', bundle['schedule'])

    def test_empty_input(self):
        bundle = build_kpi_bundle(None)
        self.assertEqual(set(bundle.keys()), set(SECTION_KEYS.keys()))


class DashboardAssemblyAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-D1', project_type=self.project_type,
            project_location=self.location_01, project_name='Dashboard Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Main', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01,
        )
        ForecastSnapshot.objects.create(
            schedule=self.schedule, snapshot_date=date(2026, 6, 1),
            schedule_performance_index=Decimal('0.8000'),
            cost_performance_index=Decimal('0.9000'),
            overall_progress_percentage=Decimal('45.00'),
            forecasted_end_date=date(2027, 2, 1), created_by=self.employee_01,
        )
        # Budget + version + total variance row.
        self.budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='Budget', status='active')
        self.version = BudgetVersion.objects.create(
            budget=self.budget, version_no=1, is_baseline=True, is_current=True,
            total_planned_cost=Decimal('1000000.000'))
        BudgetVariance.objects.create(
            version=self.version, cost_type=None, cost_center=None, as_of_date=date(2026, 6, 1),
            planned_base=Decimal('1000000'), committed_base=Decimal('200000'),
            actual_base=Decimal('300000'), variance_base=Decimal('500000'))
        # A couple of open risks (one critical).
        Risk.objects.create(company=self.company_01, risk_ref='RISK-0001', title='r1',
                            project=self.project, status='assessed', priority='critical',
                            residual_score=Decimal('16'), cost_impact_amount=Decimal('50000'))
        Risk.objects.create(company=self.company_01, risk_ref='RISK-0002', title='r2',
                            project=self.project, status='identified', priority='low')
        QualityKPISnapshot.objects.create(
            company=self.company_01, project=self.project, as_of_date=date(2026, 6, 1),
            open_defects=3, critical_defects=1, ncr_count=2,
            first_pass_yield=Decimal('80.00'))

    def test_project_health_assembles_and_persists(self):
        url = reverse('project_management:pf-dashboard-project-health', args=[self.project.project_code])
        r = self.client.get(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        data = r.data['data']
        kpis = data['kpis']
        # schedule
        self.assertEqual(kpis['schedule']['spi'], '0.8000')
        self.assertEqual(kpis['schedule']['pct_complete_actual'], '45.00')
        # cost
        self.assertEqual(kpis['cost']['bac'], '1000000.000')
        # risk
        self.assertEqual(kpis['risk']['high_critical_count'], 1)
        self.assertEqual(len(kpis['risk']['top_risks']), 2)
        # quality
        self.assertEqual(kpis['quality']['open_defects'], 3)
        # health: spi 0.80 < amber 0.85 → red schedule → composite red
        self.assertEqual(data['health'], 'red')
        self.assertEqual(data['health_breakdown']['schedule'], 'red')
        self.assertFalse(r.data['is_stale'])
        self.assertEqual(DashboardKPISnapshot.objects.filter(scope_level='project').count(), 1)

    def test_cache_first_then_refresh(self):
        url = reverse('project_management:pf-dashboard-project-health', args=[self.project.project_code])
        self.client.get(url)  # creates snapshot
        self.assertEqual(DashboardKPISnapshot.objects.count(), 1)
        # second call is cache-first (same as_of) → still 1 row (update_or_create)
        self.client.get(url + '?refresh=true')
        self.assertEqual(DashboardKPISnapshot.objects.count(), 1)

    def test_kpis_endpoint_requires_scope_ref(self):
        url = reverse('project_management:pf-dashboard-kpis')
        r = self.client.get(url, {'scope_level': 'project'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_kpis_endpoint_project(self):
        url = reverse('project_management:pf-dashboard-kpis')
        r = self.client.get(url, {'scope_level': 'project', 'scope_ref': self.project.project_code})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['data']['scope_ref'], 'PROJ-D1')
