"""
Phase 3 · Part 3 — Cost loading (resources), finance-actual sync & variance.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectBudget, BudgetVersion, BudgetLine, BudgetActualLink, BudgetVariance,
    ProjectSchedule, ScheduleTask, Resource, ResourceAssignment,
)
from project_management.planning_and_forecasting.budget_feature.utils import BudgetActualsUtils
from project_management.planning_and_forecasting.engine_core.budget.variance import (
    variance_figures, compute_variance_rows,
)
from accounting.models import (
    Currency, Account, Journal, JournalEntry, JournalLine, FiscalYear, FiscalPeriod,
)
from cost_center.models import CostCenter
from .base import PlanningAPITestBase


class _BOQStub:
    """Lightweight stand-in for a BOQBudgetingLine (engine mapping is ORM-free)."""
    def __init__(self, item_type, qty, rate, item_name):
        self.boq_item_type = item_type
        self.planned_quantity = Decimal(qty)
        self.planned_rate = Decimal(rate)
        self.boq_item = type('I', (), {'name': item_name})()


class VarianceEngineTestCase(SimpleTestCase):

    def test_variance_figures_under_and_over(self):
        under = variance_figures('1000', '200', '300')
        self.assertEqual(under['variance_base'], Decimal('500.000'))
        self.assertEqual(under['variance_pct'], Decimal('50.000'))
        over = variance_figures('1000', '0', '1200')
        self.assertEqual(over['variance_base'], Decimal('-200.000'))

    def test_compute_variance_rows_has_total(self):
        rows = compute_variance_rows(
            planned_by_type={'labor': Decimal('1000'), 'equipment': Decimal('500')},
            actual_by_type={'labor': Decimal('400')},
            committed_total=Decimal('200'))
        total = [r for r in rows if r['cost_type'] is None][0]
        self.assertEqual(total['planned_base'], Decimal('1500.000'))
        self.assertEqual(total['actual_base'], Decimal('400.000'))
        self.assertEqual(total['committed_base'], Decimal('200.000'))
        self.assertEqual(total['variance_base'], Decimal('900.000'))  # 1500 − (200 + 400)

    def test_boq_line_mapping(self):
        data = BudgetActualsUtils.build_boq_budget_line_data(_BOQStub('service', '2', '150', 'Welding'))
        self.assertEqual(data['cost_type'], 'subcontract')
        self.assertEqual(data['unit_rate'], Decimal('150'))
        self.assertEqual(data['description'], 'Welding')
        mat = BudgetActualsUtils.build_boq_budget_line_data(_BOQStub('raw_material', '5', '20', 'Cement'))
        self.assertEqual(mat['cost_type'], 'procurement')
        self.assertEqual(mat['cost_nature'], 'capex')


class CostLoadingVarianceAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-D', project_type=self.project_type,
            project_location=self.location_01, project_name='Metro')
        self.bdt = Currency.objects.create(company=self.company_01, code='BDT', name='Taka', symbol='৳')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan', created_by=self.employee_01,
            planning_start_date=date(2026, 6, 1), planning_end_date=date(2026, 6, 30))
        self.task = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Excavate', sort_order=1,
            planned_start=date(2026, 6, 1), planned_end=date(2026, 6, 5), planned_duration_days=5)
        self.budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='FY26', code='BUD-0001',
            base_currency=self.bdt, linked_schedule=self.schedule)
        self.version = BudgetVersion.objects.create(budget=self.budget, version_no=1, status='draft', is_current=True)
        self.cc = CostCenter.objects.create(company=self.company_01, cost_center_name='Civil', center_kind='cost')

    def test_load_resource_costs_from_assignments(self):
        resource = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Crew', code='RES-1',
            employee=self.employee_01, reference_source='snapshot_employee', reference_id='EMP-001')
        ResourceAssignment.objects.create(
            task=self.task, resource=resource, role='responsible', planned_hours=Decimal('8'),
            planned_cost=Decimal('800.000'), booking_type='hard', status='confirmed')

        url = reverse('project_management:budget-planning-version-load-resource-costs', kwargs={'pk': str(self.version.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data), 1)
        line = BudgetLine.objects.get(version=self.version, source='resource_load')
        self.assertEqual(line.cost_type, 'labor')
        self.assertEqual(line.planned_amount_base, Decimal('800.000'))
        self.version.refresh_from_db()
        self.assertEqual(self.version.total_planned_cost, Decimal('800.000'))

        # Re-running replaces (idempotent), not duplicates.
        self.client.post(url, {}, format='json')
        self.assertEqual(BudgetLine.objects.filter(version=self.version, source='resource_load').count(), 1)

    def _expense_account(self, code='8001'):
        return Account.objects.create(
            company=self.company_01, code=code, name=f'Expense {code}', account_type='EXPENSE',
            normal_balance='DEBIT', created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')

    def _post_journal_line(self, account, debit, cost_center):
        fy, _ = FiscalYear.objects.get_or_create(
            company=self.company_01, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            defaults={'is_active': True})
        period, _ = FiscalPeriod.objects.get_or_create(
            fiscal_year=fy, name='Jun-26',
            defaults={'start_date': date(2026, 6, 1), 'end_date': date(2026, 6, 30)})
        journal, _ = Journal.objects.get_or_create(
            company=self.company_01, code='GEN', defaults={'name': 'General', 'default_currency': self.bdt})
        entry = JournalEntry.objects.create(
            company=self.company_01, journal=journal, date=date(2026, 6, 15), period=period,
            status='POSTED', currency=self.bdt)
        JournalLine.objects.create(entry=entry, line_no=1, account=account, cost_center=cost_center,
                                   debit=Decimal(debit), credit=Decimal('0'))

    def test_sync_actuals_matches_gl_and_computes_variance(self):
        account = self._expense_account()
        line = BudgetLine.objects.create(
            version=self.version, cost_type='labor', cost_nature='opex', description='Crew',
            quantity=Decimal('1'), unit_rate=Decimal('1000'), currency=self.bdt, fx_rate=Decimal('1'),
            planned_amount=Decimal('1000.000'), planned_amount_base=Decimal('1000.000'),
            gl_account=account, cost_center=self.cc)
        self.version.total_planned_cost = Decimal('1000.000')
        self.version.save(update_fields=['total_planned_cost'])
        self._post_journal_line(account, '300.000', self.cc)

        url = reverse('project_management:budget-planning-version-sync-actuals', kwargs={'pk': str(self.version.id)})
        resp = self.client.post(url, {'as_of': '2026-06-19'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)

        self.assertEqual(BudgetActualLink.objects.filter(budget_line=line).count(), 1)
        self.assertEqual(BudgetActualLink.objects.get(budget_line=line).actual_amount_base, Decimal('300.000'))

        total = BudgetVariance.objects.get(version=self.version, cost_type__isnull=True, as_of_date=date(2026, 6, 19))
        self.assertEqual(total.planned_base, Decimal('1000.000'))
        self.assertEqual(total.actual_base, Decimal('300.000'))
        self.assertEqual(total.variance_base, Decimal('700.000'))

        # variance GET returns the latest as-of rows
        get_url = reverse('project_management:budget-planning-version-variance', kwargs={'pk': str(self.version.id)})
        gv = self.client.get(get_url)
        self.assertEqual(gv.status_code, status.HTTP_200_OK, gv.data)
        self.assertTrue(any(r['cost_type'] == 'labor' for r in gv.data))

    def test_sync_actuals_is_idempotent(self):
        account = self._expense_account('8002')
        BudgetLine.objects.create(
            version=self.version, cost_type='labor', cost_nature='opex', description='Crew',
            quantity=Decimal('1'), unit_rate=Decimal('1000'), currency=self.bdt, fx_rate=Decimal('1'),
            planned_amount=Decimal('1000.000'), planned_amount_base=Decimal('1000.000'),
            gl_account=account, cost_center=self.cc)
        self._post_journal_line(account, '250.000', self.cc)
        url = reverse('project_management:budget-planning-version-sync-actuals', kwargs={'pk': str(self.version.id)})
        self.client.post(url, {'as_of': '2026-06-19'}, format='json')
        self.client.post(url, {'as_of': '2026-06-19'}, format='json')
        self.assertEqual(BudgetActualLink.objects.count(), 1)
        self.assertEqual(BudgetVariance.objects.filter(version=self.version, as_of_date=date(2026, 6, 19),
                                                       cost_type__isnull=True).count(), 1)
