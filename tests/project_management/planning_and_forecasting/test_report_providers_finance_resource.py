"""
Phase 9 · Part 5 — Financial / Resource provider tests.

Each provider reshapes an existing Phase-3 budget fact or Phase-2 resource fact;
assertions check the report numbers reconcile with the seeded facts.
"""
from datetime import date
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from accounting.models import Currency
from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, ForecastSnapshot,
    ProjectBudget, BudgetVersion, BudgetLine, CashflowPlan, CashflowBucket, RollingForecast,
    Resource, ResourceUtilisationFact, CapacityPlan, CapacityBucket, ResourceAvailability,
)
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from .base import PlanningAPITestBase


class FinancialProvidersTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-F5', project_type=self.pt, project_location=self.location_01,
            project_name='Finance Tower')
        self.bdt = Currency.objects.create(company=self.company_01, code='BDT', name='Taka', symbol='Tk')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan', created_by=self.employee_01,
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31))
        self.budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='FY26', code='BUD-F5',
            base_currency=self.bdt, linked_schedule=self.schedule)
        self.version = BudgetVersion.objects.create(
            budget=self.budget, version_no=1, status='approved', is_current=True, is_baseline=True,
            total_planned_cost=Decimal('1000.000'))
        BudgetLine.objects.create(
            version=self.version, cost_type='labor', cost_nature='opex', description='Crew',
            quantity=Decimal('1'), unit_rate=Decimal('600'), currency=self.bdt, fx_rate=Decimal('1'),
            planned_amount=Decimal('600.000'), planned_amount_base=Decimal('600.000'))
        BudgetLine.objects.create(
            version=self.version, cost_type='material', cost_nature='opex', description='Steel',
            quantity=Decimal('1'), unit_rate=Decimal('400'), currency=self.bdt, fx_rate=Decimal('1'),
            planned_amount=Decimal('400.000'), planned_amount_base=Decimal('400.000'))
        plan = CashflowPlan.objects.create(
            budget=self.budget, period='month', start_date=date(2026, 1, 1),
            end_date=date(2026, 3, 31), currency=self.bdt, created_by=self.employee_01)
        CashflowBucket.objects.create(plan=plan, bucket_date=date(2026, 1, 1),
                                      outflow_amount=Decimal('300'), net_amount=Decimal('-300'),
                                      cumulative_amount=Decimal('-300'))
        CashflowBucket.objects.create(plan=plan, bucket_date=date(2026, 2, 1),
                                      outflow_amount=Decimal('300'), net_amount=Decimal('-300'),
                                      cumulative_amount=Decimal('-600'))
        RollingForecast.objects.create(
            budget=self.budget, as_of_date=date(2026, 3, 1), bac_base=Decimal('1000.000'),
            actual_base=Decimal('400.000'), cpi=Decimal('0.9000'), etc_base=Decimal('666.667'),
            eac_base=Decimal('1111.111'), method='evm_cpi')
        ForecastSnapshot.objects.create(
            schedule=self.schedule, snapshot_date=date(2026, 3, 1),
            planned_value=Decimal('500'), earned_value=Decimal('450'), actual_cost=Decimal('500'),
            schedule_performance_index=Decimal('0.9000'), cost_performance_index=Decimal('0.9000'),
            estimate_at_completion=Decimal('1111.111'), vac=Decimal('-111.111'),
            created_by=self.employee_01)

    def _run(self, code, **params):
        url = reverse('project_management:pf-report-run')
        return self.client.post(url, {'code': code,
                                      'params': {'company_id': self.company_01.pk, **params}}, format='json')

    def test_cost_breakdown(self):
        r = self._run('cost_breakdown', scope_ref='PROJ-F5')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        rows = {row['cost_type']: row for row in r.data['result_json']['rows']}
        self.assertEqual(rows['labor']['planned_base'], '600.0')
        self.assertEqual(r.data['result_json']['summary']['total_planned_base'], '1000.0')

    def test_cash_flow_projection(self):
        r = self._run('cash_flow_projection', scope_ref='PROJ-F5')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 2)
        self.assertEqual(r.data['result_json']['summary']['closing_cumulative'], '-600.000')

    def test_evm_report(self):
        r = self._run('evm_report', scope_ref='PROJ-F5')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        metrics = {row['metric']: row['value'] for row in r.data['result_json']['rows']}
        self.assertEqual(metrics['cpi'], '0.9000')
        self.assertEqual(metrics['vac'], '-111.1110')

    def test_forecast_cost(self):
        r = self._run('forecast_cost', scope_ref='PROJ-F5')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        metrics = {row['metric']: row['value'] for row in r.data['result_json']['rows']}
        self.assertEqual(metrics['eac'], '1111.111')
        self.assertEqual(r.data['result_json']['summary']['method'], 'evm_cpi')


class ResourceProvidersTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.r1 = Resource.objects.create(company=self.company_01, resource_type='personnel',
                                           name='Alice', code='RES-001', reference_source='internal')
        self.r2 = Resource.objects.create(company=self.company_01, resource_type='equipment',
                                           name='Crane', code='RES-002', reference_source='internal')
        ResourceUtilisationFact.objects.create(
            resource=self.r1, period_date=date(2026, 3, 1), available_hours=Decimal('40'),
            allocated_hours=Decimal('48'), utilisation_pct=Decimal('120.00'))
        ResourceUtilisationFact.objects.create(
            resource=self.r2, period_date=date(2026, 3, 1), available_hours=Decimal('40'),
            allocated_hours=Decimal('10'), utilisation_pct=Decimal('25.00'))
        cap = CapacityPlan.objects.create(company=self.company_01, scope='company', period='month',
                                          start_date=date(2026, 1, 1), end_date=date(2026, 3, 31))
        CapacityBucket.objects.create(plan=cap, resource=self.r1, bucket_date=date(2026, 1, 1),
                                      available_hours=Decimal('40'), demand_hours=Decimal('50'))
        ResourceAvailability.objects.create(resource=self.r1, date=date(2026, 3, 2),
                                            available_hours=Decimal('8'))

    def _run(self, code, **params):
        url = reverse('project_management:pf-report-run')
        return self.client.post(url, {'code': code,
                                      'params': {'company_id': self.company_01.pk, **params}}, format='json')

    def test_resource_utilisation_summary(self):
        r = self._run('resource_utilisation')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        summary = r.data['result_json']['summary']
        self.assertEqual(summary['resource_count'], 2)
        self.assertEqual(summary['overallocation_count'], 1)
        self.assertEqual(summary['bench_count'], 1)
        self.assertEqual(summary['avg_utilisation'], 72.5)

    def test_over_allocation(self):
        r = self._run('over_allocation')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['resource'], 'Alice')

    def test_under_utilisation(self):
        r = self._run('under_utilisation')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['resource'], 'Crane')

    def test_capacity_forecast_net(self):
        r = self._run('capacity_forecast')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        row = r.data['result_json']['rows'][0]
        self.assertEqual(row['net_hours'], '-10.0')  # 40 available - 50 demand

    def test_availability_report(self):
        r = self._run('availability_report')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['resource'], 'Alice')
