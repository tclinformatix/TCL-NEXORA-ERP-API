"""
Phase 11 — Construction WIP report integration tests (G2).

Verifies the assembled report fields and that over/under-billing reconciles to the
F2 GL position (last posted POC run's unbilled/deferred).
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from cost_center.models import CostCenter

from project_management.planning_and_forecasting.models import (
    Contract, InterimPaymentCertificate, WIPBalance, RevenueRecognitionRun,
)
from project_management.planning_and_forecasting.wip_feature.utils.wip_report_utils import WIPReportUtils

TODAY = date.today()


class TestWIPReport(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="WR1", company_name="WIP Report Co", company_short_name="WRC",
        )
        cls.project = Project.objects.create(project_code="PRJ-WR-01", project_name="WIP Report Project")
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="WR CC",
            cost_center_project=cls.project, center_kind="profit",
        )
        cls.contract = Contract.objects.create(
            company=cls.company, project=cls.project, contract_no="CON-WR-01", title="WR Contract",
            contract_value=Decimal("200000.000"), status="active", cost_center=cls.cost_center,
        )
        # Cost incurred (capitalized) 60,000; estimate 100,000 → 60% complete.
        WIPBalance.objects.create(
            company=cls.company, project=cls.project, cost_center=cls.cost_center, item_category=None,
            capitalized_base=Decimal("60000.000"), relieved_base=Decimal("0.000"),
        )

    def _request(self, **params):
        user = SimpleNamespace(employee_id="X", is_authenticated=True, id=1, username="x", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params=params)

    def _report(self, **params):
        return WIPReportUtils(self._request(**params)).wip_report()

    def test_underbilled_report_fields(self):
        # Billed 90,000 (< earned 120,000) → underbilled 30,000.
        InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-WR-1",
            period_from=TODAY, period_to=TODAY, gross_work_value=Decimal("90000.000"),
            escalation_amount=Decimal("0.000"), net_certified_amount=Decimal("85000.000"), status="certified",
        )
        # No RollingForecast → estimate falls back to 0; pass an explicit estimate via a posted run instead.
        RevenueRecognitionRun.objects.create(
            company=self.company, contract=self.contract, project=self.project, run_no="RR-001",
            method="cost_to_cost", as_of_date=TODAY, percent_complete=Decimal("60.000"),
            contract_value_snapshot=Decimal("200000.000"), estimated_cost_snapshot=Decimal("100000.000"),
            cost_incurred_to_date=Decimal("60000.000"),
            recognised_revenue_to_date=Decimal("120000.000"), recognised_cost_to_date=Decimal("60000.000"),
            billed_to_date=Decimal("90000.000"), unbilled_amount=Decimal("30000.000"),
            deferred_amount=Decimal("0.000"), status="posted",
        )

        r = self._report(contract=str(self.contract.pk))
        self.assertEqual(r['total_contract_value'], Decimal("200000.000"))
        self.assertEqual(r['amount_billed_to_date'], Decimal("90000.000"))
        self.assertEqual(r['total_costs_to_date'], Decimal("60000.000"))
        # No RollingForecast seeded → revised estimate 0 → % falls back to 0 here; assert billing math
        # using the contract value and billed only when estimate present is covered below.
        self.assertEqual(r['wip_outstanding'], Decimal("60000.000"))
        # GL reconciliation surfaces the last posted run.
        self.assertEqual(r['gl_reconciliation']['gl_unbilled_receivable'], "30000.000")
        self.assertEqual(r['gl_reconciliation']['last_run_no'], "RR-001")

    def test_over_under_billing_with_estimate(self):
        # Seed a rolling forecast so the revised estimate (and % complete) is real.
        from project_management.planning_and_forecasting.models import ProjectBudget, BudgetVersion, RollingForecast
        from accounting.models import Currency
        currency = Currency.objects.create(company=self.company, code="BDT", name="Taka", symbol="BDT")
        budget = ProjectBudget.objects.create(project=self.project, company=self.company, base_currency=currency)
        RollingForecast.objects.create(
            budget=budget, as_of_date=TODAY, bac_base=Decimal("100000.000"),
            actual_base=Decimal("60000.000"), eac_base=Decimal("100000.000"), method="evm_cpi",
        )
        InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-WR-2",
            period_from=TODAY, period_to=TODAY, gross_work_value=Decimal("90000.000"),
            escalation_amount=Decimal("0.000"), net_certified_amount=Decimal("90000.000"), status="certified",
        )

        r = self._report(contract=str(self.contract.pk))
        # 60,000 / 100,000 = 60% → earned 120,000; billed 90,000 → underbilled 30,000.
        self.assertEqual(r['revised_estimated_cost'], Decimal("100000.000"))
        self.assertEqual(r['percent_complete'], Decimal("60.000"))
        self.assertEqual(r['earned_revenue'], Decimal("120000.000"))
        self.assertEqual(r['over_under_billed'], Decimal("30000.000"))
        self.assertEqual(r['underbilled_unbilled_receivable'], Decimal("30000.000"))
        self.assertEqual(r['overbilled_deferred_revenue'], Decimal("0.000"))
        self.assertEqual(r['billing_status'], "underbilled")
        self.assertEqual(r['gross_profit_to_date'], Decimal("60000.000"))  # 120,000 − 60,000

    def test_report_without_contract(self):
        """Project has material-issue WIP but no contract → report still generates,
        contract-derived fields degrade to zero, contract_no is None."""
        project = Project.objects.create(project_code="PRJ-WR-NC", project_name="No-Contract Project")
        cc = CostCenter.objects.create(
            company=self.company, cost_center_name="NC CC",
            cost_center_project=project, center_kind="profit",
        )
        WIPBalance.objects.create(
            company=self.company, project=project, cost_center=cc, item_category=None,
            capitalized_base=Decimal("45000.000"), relieved_base=Decimal("5000.000"),
        )

        r = self._report(project_code="PRJ-WR-NC", company_id=str(self.company.id))
        self.assertIsNone(r['contract_no'])
        self.assertEqual(r['project_code'], "PRJ-WR-NC")
        self.assertEqual(r['total_contract_value'], Decimal("0.000"))
        self.assertEqual(r['total_costs_to_date'], Decimal("45000.000"))
        self.assertEqual(r['wip_outstanding'], Decimal("40000.000"))  # 45,000 − 5,000
        self.assertEqual(r['wip_relieved'], Decimal("5000.000"))
        self.assertEqual(r['amount_billed_to_date'], Decimal("0.000"))
        self.assertEqual(r['billing_status'], "balanced")
        self.assertIsNone(r['gl_reconciliation']['last_run_no'])

    def test_overbilled_status(self):
        from project_management.planning_and_forecasting.models import ProjectBudget, RollingForecast
        from accounting.models import Currency
        currency = Currency.objects.create(company=self.company, code="BDT", name="Taka", symbol="BDT")
        budget = ProjectBudget.objects.create(project=self.project, company=self.company, base_currency=currency)
        RollingForecast.objects.create(
            budget=budget, as_of_date=TODAY, bac_base=Decimal("100000.000"),
            actual_base=Decimal("60000.000"), eac_base=Decimal("100000.000"), method="evm_cpi",
        )
        # Billed 150,000 > earned 120,000 → overbilled 30,000.
        InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-WR-3",
            period_from=TODAY, period_to=TODAY, gross_work_value=Decimal("150000.000"),
            escalation_amount=Decimal("0.000"), net_certified_amount=Decimal("150000.000"), status="certified",
        )
        r = self._report(contract=str(self.contract.pk))
        self.assertEqual(r['over_under_billed'], Decimal("-30000.000"))
        self.assertEqual(r['overbilled_deferred_revenue'], Decimal("30000.000"))
        self.assertEqual(r['billing_status'], "overbilled")
