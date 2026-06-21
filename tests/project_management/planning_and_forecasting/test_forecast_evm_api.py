"""
API tests for the Schedule Forecast Engine — Part 2 (EVM + ForecastSnapshot).

Covers schedule-only EVM (no budget linked) and full cost EVM (budget linked via
ProjectBudget.linked_schedule with lines cost-loaded to tasks + actual links).
"""
from datetime import date
from decimal import Decimal
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, ForecastSnapshot,
    ProjectBudget, BudgetVersion, BudgetLine, BudgetActualLink,
)
from .base import PlanningAPITestBase


class ForecastEVMAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-EVM', project_type=self.project_type,
            project_location=self.location_01, project_name='EVM Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='active',
            planning_start_date='2026-06-01', planning_end_date='2026-06-30',
            created_by=self.employee_01,
        )
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-05', planned_duration_days=5,
            progress_percentage=Decimal('100.00'), sort_order=1)
        self.b = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='B', task_type='activity',
            planned_start='2026-06-08', planned_end='2026-06-12', planned_duration_days=5,
            progress_percentage=Decimal('0.00'), sort_order=2)

    def _evm(self, **params):
        url = reverse('project_management:forecast-schedule-evm', args=[str(self.schedule.id)])
        return self.client.get(url, params)

    # ---------- schedule-only ----------
    def test_evm_schedule_only(self):
        resp = self._evm(as_of='2026-06-30')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertFalse(resp.data['budget_linked'])
        self.assertEqual(resp.data['method'], 'spi')
        # 1 of 2 equal-duration tasks done -> SPI 0.5
        self.assertEqual(Decimal(resp.data['spi']), Decimal('0.5000'))
        self.assertIsNone(resp.data['cpi'])             # no cost data
        self.assertEqual(ForecastSnapshot.objects.filter(schedule=self.schedule).count(), 1)

    # ---------- with budget ----------
    def _build_budget(self):
        budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='Budget v1',
            linked_schedule=self.schedule, created_by=self.employee_01,
        )
        version = BudgetVersion.objects.create(
            budget=budget, version_no=1, status='frozen', is_baseline=True, is_current=True,
            total_planned_cost=Decimal('2000.000'),
        )
        la = BudgetLine.objects.create(version=version, cost_type='labor', schedule_task=self.a,
                                       planned_amount_base=Decimal('1000.000'))
        BudgetLine.objects.create(version=version, cost_type='labor', schedule_task=self.b,
                                  planned_amount_base=Decimal('1000.000'))
        BudgetActualLink.objects.create(budget_line=la, actual_source='gl_journal',
                                        actual_reference_id='J1', actual_amount_base=Decimal('800.000'),
                                        actual_date=date(2026, 6, 10))
        return version

    def test_evm_with_budget(self):
        self._build_budget()
        resp = self._evm(as_of='2026-06-30')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(resp.data['budget_linked'])
        self.assertEqual(resp.data['method'], 'cpi')
        # A done (1000), B not (0) -> EV 1000; PV fully planned 2000 -> SPI 0.5
        self.assertEqual(Decimal(resp.data['ev']), Decimal('1000.0000'))
        self.assertEqual(Decimal(resp.data['pv']), Decimal('2000.0000'))
        self.assertEqual(Decimal(resp.data['spi']), Decimal('0.5000'))
        # AC 800 -> CPI 1.25, EAC 1600
        self.assertEqual(Decimal(resp.data['cpi']), Decimal('1.2500'))
        self.assertEqual(Decimal(resp.data['eac']), Decimal('1600.0000'))
        self.assertLess(resp.data['schedule_variance_days'], 0)   # behind

        snap = ForecastSnapshot.objects.get(schedule=self.schedule, snapshot_date='2026-06-30')
        self.assertEqual(snap.method, 'cpi')
        self.assertEqual(snap.cost_performance_index, Decimal('1.2500'))

    def test_evm_idempotent_per_date(self):
        self._build_budget()
        self._evm(as_of='2026-06-30')
        self._evm(as_of='2026-06-30')
        self.assertEqual(ForecastSnapshot.objects.filter(schedule=self.schedule, snapshot_date='2026-06-30').count(), 1)

    def test_snapshots_trend_endpoint(self):
        self._build_budget()
        self._evm(as_of='2026-06-15')
        self._evm(as_of='2026-06-30')
        url = reverse('project_management:forecast-schedule-snapshots', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['count'], 2)
