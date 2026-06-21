"""
Phase 3 · Part 1 — Budget authoring, rollup, multi-currency, tax, allocation & revision.
"""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectBudget, BudgetVersion, BudgetLine,
)
from project_management.planning_and_forecasting.engine_core.budget.rollup import (
    compute_line_amounts, rollup_lines,
)
from accounting.models import Currency, FxRate
from accounting.tax_management.models import TaxCode
from cost_center.models import CostCenter
from .base import PlanningAPITestBase


class BudgetEngineTestCase(SimpleTestCase):

    def test_compute_line_amounts_base_conversion(self):
        out = compute_line_amounts(quantity='10', unit_rate='100', fx_rate='1')
        self.assertEqual(out['planned_amount'], Decimal('1000.000'))
        self.assertEqual(out['planned_amount_base'], Decimal('1000.000'))

    def test_compute_line_amounts_recoverable_vat_vs_tax(self):
        vat = compute_line_amounts('1', '1000', '1', tax_rate='15', recoverable=True)
        self.assertEqual(vat['vat_amount'], Decimal('150.000'))
        self.assertEqual(vat['tax_amount'], Decimal('0.000'))
        ait = compute_line_amounts('1', '1000', '1', tax_rate='5', recoverable=False)
        self.assertEqual(ait['tax_amount'], Decimal('50.000'))
        self.assertEqual(ait['vat_amount'], Decimal('0.000'))

    def test_rollup_lines_total_includes_tax_and_contingency(self):
        lines = [
            {'planned_amount_base': '1000', 'tax_amount': '0', 'cost_type': 'labor', 'cost_nature': 'opex'},
            {'planned_amount_base': '500', 'tax_amount': '50', 'cost_type': 'procurement', 'cost_nature': 'capex'},
        ]
        result = rollup_lines(lines, contingency=Decimal('100'))
        self.assertEqual(result['subtotal_base'], Decimal('1500.000'))
        self.assertEqual(result['tax_total_base'], Decimal('50.000'))
        self.assertEqual(result['total_planned_cost'], Decimal('1650.000'))
        self.assertEqual(result['by_nature']['capex'], Decimal('500.000'))
        self.assertEqual(result['by_cost_type']['labor'], Decimal('1000.000'))


class BudgetAuthoringAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-B', project_type=self.project_type,
            project_location=self.location_01, project_name='Bridge')
        self.bdt = Currency.objects.create(company=self.company_01, code='BDT', name='Taka', symbol='৳')
        self.usd = Currency.objects.create(company=self.company_01, code='USD', name='Dollar', symbol='$')
        FxRate.objects.create(company=self.company_01, from_currency=self.usd, to_currency=self.bdt, rate=Decimal('110.000'))

    # ---- helpers ----
    def _create_budget(self, **overrides):
        url = reverse('project_management:budget-planning-budget-create-budget')
        payload = {'project': str(self.project.pk), 'title': 'FY26 Budget',
                   'budget_class': 'mixed', 'base_currency': self.bdt.id}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def _current_version_id(self, budget_id):
        url = reverse('project_management:budget-planning-version-fetch-versions')
        resp = self.client.get(url, {'budget': budget_id})
        return resp.data[0]['id']

    def _add_line(self, version_id, **fields):
        url = reverse('project_management:budget-planning-line-create-line')
        payload = {'version': version_id, 'cost_type': 'labor', 'cost_nature': 'opex',
                   'description': 'Line', 'quantity': '10', 'unit_rate': '100', 'currency': self.bdt.id}
        payload.update(fields)
        return self.client.post(url, payload, format='json')

    # ---- tests ----
    def test_create_budget_autocreates_draft_version(self):
        resp = self._create_budget()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        budget_id = resp.data['id']
        self.assertTrue(ProjectBudget.objects.filter(pk=budget_id).exists())
        versions = BudgetVersion.objects.filter(budget_id=budget_id)
        self.assertEqual(versions.count(), 1)
        self.assertEqual(versions.first().status, 'draft')
        self.assertTrue(versions.first().is_current)

    def test_lines_rollup_into_version_total(self):
        budget_id = self._create_budget().data['id']
        vid = self._current_version_id(budget_id)
        self.assertEqual(self._add_line(vid, quantity='10', unit_rate='100').status_code, status.HTTP_201_CREATED)
        r2 = self._add_line(vid, cost_type='procurement', cost_nature='capex', quantity='5', unit_rate='200')
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED, r2.data)
        self.assertEqual(Decimal(r2.data['planned_amount_base']), Decimal('1000.000'))
        version = BudgetVersion.objects.get(pk=vid)
        self.assertEqual(version.total_planned_cost, Decimal('2000.000'))

    def test_multicurrency_line_snapshots_fx_rate(self):
        budget_id = self._create_budget().data['id']
        vid = self._current_version_id(budget_id)
        resp = self._add_line(vid, cost_type='equipment', currency=self.usd.id, quantity='1', unit_rate='100')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Decimal(resp.data['fx_rate']), Decimal('110.000000'))
        self.assertEqual(Decimal(resp.data['planned_amount_base']), Decimal('11000.000'))

    def test_tax_code_drives_vat_vs_cost(self):
        ait = TaxCode.objects.create(company=self.company_01, code='AIT5', name='AIT 5%',
                                     tax_type='WITHHOLDING_AIT', rate=Decimal('5.000'))
        budget_id = self._create_budget().data['id']
        vid = self._current_version_id(budget_id)
        resp = self._add_line(vid, quantity='1', unit_rate='1000', tax_code=str(ait.id))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Decimal(resp.data['tax_amount']), Decimal('50.000'))
        # non-recoverable tax adds to version total cost: 1000 + 50
        self.assertEqual(BudgetVersion.objects.get(pk=vid).total_planned_cost, Decimal('1050.000'))

    def test_allocation_must_sum_to_100(self):
        cc = CostCenter.objects.create(company=self.company_01, cost_center_name='Civil', center_kind='cost')
        pc = CostCenter.objects.create(company=self.company_01, cost_center_name='Tolling', center_kind='profit')
        budget_id = self._create_budget().data['id']
        vid = self._current_version_id(budget_id)
        self._add_line(vid, quantity='10', unit_rate='100')  # total 1000

        url = reverse('project_management:budget-planning-version-set-allocations', kwargs={'pk': vid})
        bad = self.client.post(url, {'allocations': [
            {'cost_center': str(cc.id), 'allocation_pct': '50'},
            {'profit_center': str(pc.id), 'allocation_pct': '30'},
        ]}, format='json')
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

        ok = self.client.post(url, {'allocations': [
            {'cost_center': str(cc.id), 'allocation_pct': '60'},
            {'profit_center': str(pc.id), 'allocation_pct': '40'},
        ]}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        amounts = {Decimal(a['allocation_pct']): Decimal(a['amount_base']) for a in ok.data}
        self.assertEqual(amounts[Decimal('60.000')], Decimal('600.000'))
        self.assertEqual(amounts[Decimal('40.000')], Decimal('400.000'))

    def test_create_revision_deep_clones_lines(self):
        budget_id = self._create_budget().data['id']
        vid = self._current_version_id(budget_id)
        self._add_line(vid, quantity='10', unit_rate='100')
        self._add_line(vid, cost_type='procurement', quantity='2', unit_rate='50')

        url = reverse('project_management:budget-planning-version-create-revision', kwargs={'pk': vid})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        new_vid = resp.data['id']
        self.assertEqual(resp.data['version_no'], 2)
        self.assertEqual(resp.data['version_type'], 'revised')
        self.assertEqual(BudgetLine.objects.filter(version_id=new_vid).count(), 2)
        # original version is no longer current
        self.assertFalse(BudgetVersion.objects.get(pk=vid).is_current)
        self.assertTrue(BudgetVersion.objects.get(pk=new_vid).is_current)
        # rollup carried over
        self.assertEqual(BudgetVersion.objects.get(pk=new_vid).total_planned_cost, Decimal('1100.000'))
