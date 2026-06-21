"""
Phase 3 · Part 4 — Cashflow time-phasing & rolling forecast (ETC/EAC).
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectBudget, BudgetVersion, BudgetLine, BudgetActualLink,
    CashflowPlan, RollingForecast, ProjectSchedule, ScheduleTask,
)
from project_management.planning_and_forecasting.engine_core.budget.cashflow import (
    bucket_key, iter_buckets, time_phase_costs,
)
from project_management.planning_and_forecasting.engine_core.budget.forecast import rolling_forecast
from accounting.models import Currency
from .base import PlanningAPITestBase


class CashflowEngineTestCase(SimpleTestCase):

    def test_bucket_key_month_and_quarter(self):
        self.assertEqual(bucket_key(date(2026, 6, 15), 'month'), date(2026, 6, 1))
        self.assertEqual(bucket_key(date(2026, 5, 20), 'quarter'), date(2026, 4, 1))

    def test_iter_buckets_spans_months(self):
        buckets = list(iter_buckets(date(2026, 6, 10), date(2026, 8, 2), 'month'))
        self.assertEqual(buckets, [date(2026, 6, 1), date(2026, 7, 1), date(2026, 8, 1)])

    def test_time_phase_splits_evenly(self):
        items = [{'amount': Decimal('900'), 'start': date(2026, 6, 1), 'end': date(2026, 8, 15), 'cost_type': 'labor'}]
        rows = time_phase_costs(items, 'month')
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['outflow'], Decimal('300.000'))
        self.assertEqual(sum(r['outflow'] for r in rows), Decimal('900.000'))


class ForecastEngineTestCase(SimpleTestCase):

    def test_evm_cpi_overrun(self):
        out = rolling_forecast(Decimal('1000'), Decimal('400'), Decimal('0.8'), method='evm_cpi')
        self.assertEqual(out['eac_base'], Decimal('1250.000'))   # 1000 / 0.8
        self.assertEqual(out['etc_base'], Decimal('850.000'))    # 1250 - 400

    def test_manual(self):
        out = rolling_forecast(Decimal('1000'), Decimal('400'), method='manual', etc_manual=Decimal('500'))
        self.assertEqual(out['etc_base'], Decimal('500.000'))
        self.assertEqual(out['eac_base'], Decimal('900.000'))


class CashflowForecastAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-E', project_type=self.project_type,
            project_location=self.location_01, project_name='Port')
        self.bdt = Currency.objects.create(company=self.company_01, code='BDT', name='Taka', symbol='৳')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan', created_by=self.employee_01,
            planning_start_date=date(2026, 6, 1), planning_end_date=date(2026, 8, 31))
        self.task = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Build', sort_order=1,
            planned_start=date(2026, 6, 1), planned_end=date(2026, 8, 31), planned_duration_days=90)
        self.budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='FY26', code='BUD-0001',
            base_currency=self.bdt, linked_schedule=self.schedule)
        self.version = BudgetVersion.objects.create(
            budget=self.budget, version_no=1, status='approved', is_current=True, is_baseline=True,
            total_planned_cost=Decimal('900.000'))

    def test_generate_cashflow_time_phases_and_nets_inflows(self):
        BudgetLine.objects.create(
            version=self.version, cost_type='labor', cost_nature='opex', schedule_task=self.task,
            description='Crew', quantity=Decimal('1'), unit_rate=Decimal('900'), currency=self.bdt,
            fx_rate=Decimal('1'), planned_amount=Decimal('900.000'), planned_amount_base=Decimal('900.000'))

        url = reverse('project_management:budget-planning-cashflow-generate')
        resp = self.client.post(url, {
            'budget': str(self.budget.id), 'period': 'month',
            'inflows': [{'date': '2026-08-15', 'amount': '900'}],
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        buckets = resp.data['buckets']
        self.assertEqual(len(buckets), 3)  # Jun, Jul, Aug
        self.assertEqual(Decimal(buckets[0]['outflow_amount']), Decimal('300.000'))
        # cumulative ends at 0 (900 out spread, 900 in at Aug)
        self.assertEqual(Decimal(buckets[-1]['cumulative_amount']), Decimal('0.000'))

        # regenerating replaces, not duplicates
        self.client.post(url, {'budget': str(self.budget.id), 'period': 'month'}, format='json')
        self.assertEqual(CashflowPlan.objects.filter(budget=self.budget, period='month').count(), 1)

    def test_recompute_rolling_forecast_evm(self):
        line = BudgetLine.objects.create(
            version=self.version, cost_type='labor', cost_nature='opex', description='Crew',
            quantity=Decimal('1'), unit_rate=Decimal('900'), currency=self.bdt, fx_rate=Decimal('1'),
            planned_amount=Decimal('900.000'), planned_amount_base=Decimal('900.000'))
        BudgetActualLink.objects.create(
            budget_line=line, actual_source='gl_journal', actual_reference_id='J1',
            actual_amount_base=Decimal('400.000'), actual_date=date(2026, 7, 1))

        url = reverse('project_management:budget-planning-rolling-forecast-recompute')
        resp = self.client.post(url, {'budget': str(self.budget.id), 'cpi': '0.9', 'method': 'evm_cpi'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Decimal(resp.data['bac_base']), Decimal('900.000'))
        self.assertEqual(Decimal(resp.data['actual_base']), Decimal('400.000'))
        self.assertEqual(Decimal(resp.data['eac_base']), Decimal('1000.000'))  # 900 / 0.9
        self.assertEqual(RollingForecast.objects.filter(budget=self.budget).count(), 1)
