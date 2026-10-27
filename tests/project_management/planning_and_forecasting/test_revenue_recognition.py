"""
Phase 11 — POC revenue recognition + automated WIP relief integration tests (F2).

Verifies the recognition run end-to-end:
  * cost-to-cost % drives recognised revenue/cost,
  * the period cost relieves WIP → COGS (F1 path) — Dr COGS / Cr WIP, balance drops,
  * the revenue reconciliation books Dr Unbilled Receivable / Cr Revenue (underbilled)
    or Dr Revenue / Cr Deferred Revenue (overbilled),
  * reversal undoes both the revenue entry and the WIP relief.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalLine, CompanyAccountingConfig,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from cost_center.models import CostCenter

from project_management.planning_and_forecasting.models import (
    ConstructionAccountingConfig, Contract, InterimPaymentCertificate,
    WIPBalance, WIPReliefDocument, RevenueRecognitionRun,
)
from project_management.planning_and_forecasting.construction_billing.revenue_recognition_utils import (
    RevenueRecognitionUtils,
)

TODAY = date.today()


class TestRevenueRecognition(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="RR1", company_name="RevRec Co", company_short_name="RR",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="RRUSR1", company_reference_id="RR1",
            employee_full_name="RR Tester", employee_status="active",
        )
        cls.currency = Currency.objects.create(company=cls.company, code="BDT", name="Taka", symbol="BDT")
        CompanyAccountingConfig.objects.get_or_create(company=cls.company, defaults={'currency': cls.currency})

        def acct(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
            )

        cls.wip = acct("1400", "WIP Control", "ASSET", "DEBIT")
        cls.cogs = acct("5100", "Contract COGS", "EXPENSE", "DEBIT")
        cls.revenue = acct("7100", "Contract Revenue", "REVENUE", "CREDIT")
        cls.unbilled = acct("1500", "Unbilled Receivable", "ASSET", "DEBIT")
        cls.deferred = acct("2300", "Deferred Revenue", "LIABILITY", "CREDIT")

        cls.journal = Journal.objects.create(
            company=cls.company, name="General Journal", category="GENERAL", default_currency=cls.currency,
        )
        cls.fy = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        cls.period = FiscalPeriod.objects.create(
            fiscal_year=cls.fy, name="Current", start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status="OPEN",
        )
        ConstructionAccountingConfig.objects.create(
            company=cls.company, revenue_account=cls.revenue,
            unbilled_receivable_account=cls.unbilled, deferred_revenue_account=cls.deferred,
            wip_control_account=cls.wip, cogs_account=cls.cogs,
            revenue_recognition_journal=cls.journal,
        )
        cls.project = Project.objects.create(project_code="PRJ-RR-01", project_name="RevRec Project")
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="RR CC",
            cost_center_project=cls.project, center_kind="profit",
        )
        cls.contract = Contract.objects.create(
            company=cls.company, project=cls.project, contract_no="CON-RR-01", title="RR Contract",
            contract_value=Decimal("200000.000"), status="active", cost_center=cls.cost_center,
        )

    def setUp(self):
        # Cost incurred (capitalized to WIP) = 60,000 → cost-to-cost 60% of 100,000 estimate.
        WIPBalance.objects.create(
            company=self.company, project=self.project, cost_center=self.cost_center,
            item_category=None, capitalized_base=Decimal("60000.000"), relieved_base=Decimal("0.000"),
        )

    def _request(self):
        user = SimpleNamespace(employee_id="RRUSR1", is_authenticated=True, id=1, username="rruser", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params={}, data={})

    def _utils(self):
        return RevenueRecognitionUtils(self._request())

    def _run_and_post(self, payload):
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            utils = self._utils()
            created = utils.run({**payload, 'contract': str(self.contract.pk)})
            return utils.post(created['id'])

    def test_underbilled_recognition_posts_unbilled_and_relieves_wip(self):
        result = self._run_and_post({'estimated_cost': '100000.000', 'method': 'cost_to_cost'})

        run = RevenueRecognitionRun.objects.get(pk=result['id'])
        self.assertEqual(run.status, 'posted')
        self.assertEqual(run.percent_complete, Decimal("60.000"))
        self.assertEqual(run.recognised_revenue_to_date, Decimal("120000.000"))
        self.assertEqual(run.recognised_cost_to_date, Decimal("60000.000"))
        self.assertEqual(run.unbilled_amount, Decimal("120000.000"))
        self.assertEqual(run.deferred_amount, Decimal("0.000"))

        # Revenue reconciliation entry: Dr Unbilled 120,000 / Cr Revenue 120,000.
        rev_lines = {jl.account_id: jl for jl in JournalLine.objects.filter(entry=run.journal_entry)}
        self.assertEqual(rev_lines[self.unbilled.pk].debit, Decimal("120000.000"))
        self.assertEqual(rev_lines[self.revenue.pk].credit, Decimal("120000.000"))

        # WIP relief (F1 path): Dr COGS 60,000 / Cr WIP 60,000; balance fully relieved.
        self.assertIsNotNone(run.wip_relief_id)
        self.assertEqual(run.wip_relief.status, 'approved')
        relief_lines = list(JournalLine.objects.filter(entry=run.wip_relief.journal_entry))
        self.assertEqual(sum((jl.debit for jl in relief_lines), Decimal("0")), Decimal("60000.000"))
        cogs_line = next(jl for jl in relief_lines if jl.account_id == self.cogs.pk)
        self.assertEqual(cogs_line.debit, Decimal("60000.000"))
        bal = WIPBalance.objects.get(project=self.project, cost_center=self.cost_center, item_category__isnull=True)
        self.assertEqual(bal.relieved_base, Decimal("60000.000"))
        self.assertEqual(bal.outstanding_base, Decimal("0.000"))

    def test_overbilled_recognition_posts_deferred_revenue(self):
        # Billed 150,000 (certified IPC) > recognised 120,000 → deferred 30,000.
        InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-RR-1",
            period_from=TODAY, period_to=TODAY, gross_work_value=Decimal("150000.000"),
            escalation_amount=Decimal("0.000"), net_certified_amount=Decimal("150000.000"), status="certified",
        )
        result = self._run_and_post({'estimated_cost': '100000.000', 'method': 'cost_to_cost'})

        run = RevenueRecognitionRun.objects.get(pk=result['id'])
        self.assertEqual(run.billed_to_date, Decimal("150000.000"))
        self.assertEqual(run.unbilled_amount, Decimal("0.000"))
        self.assertEqual(run.deferred_amount, Decimal("30000.000"))

        rev_lines = list(JournalLine.objects.filter(entry=run.journal_entry))
        total_debit = sum((jl.debit for jl in rev_lines), Decimal("0"))
        total_credit = sum((jl.credit for jl in rev_lines), Decimal("0"))
        self.assertEqual(total_debit, total_credit)
        deferred_line = next(jl for jl in rev_lines if jl.account_id == self.deferred.pk)
        revenue_line = next(jl for jl in rev_lines if jl.account_id == self.revenue.pk)
        self.assertEqual(deferred_line.credit, Decimal("30000.000"))
        self.assertEqual(revenue_line.debit, Decimal("30000.000"))

    def test_reverse_undoes_revenue_and_wip_relief(self):
        result = self._run_and_post({'estimated_cost': '100000.000', 'method': 'cost_to_cost'})
        run_id = result['id']

        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            self._utils().reverse(run_id)

        run = RevenueRecognitionRun.objects.get(pk=run_id)
        self.assertEqual(run.status, 'reversed')
        self.assertEqual(run.wip_relief.status, 'reversed')
        # WIP restored.
        bal = WIPBalance.objects.get(project=self.project, cost_center=self.cost_center, item_category__isnull=True)
        self.assertEqual(bal.relieved_base, Decimal("0.000"))
        self.assertEqual(bal.outstanding_base, Decimal("60000.000"))
        # Neither voucher had been posted by Finance yet, so both are withdrawn (archived), not mirrored.
        self.assertEqual(run.journal_entry.status, 'ARCHIVED')
        self.assertEqual(run.wip_relief.journal_entry.status, 'ARCHIVED')
        self.assertFalse(JournalLine.objects.filter(entry__reversal_of=run.journal_entry).exists())

    def test_reverse_of_a_posted_run_routes_a_mirror_voucher(self):
        result = self._run_and_post({'estimated_cost': '100000.000', 'method': 'cost_to_cost'})
        run = RevenueRecognitionRun.objects.get(pk=result['id'])
        for entry in (run.journal_entry, run.wip_relief.journal_entry):
            entry.status = 'POSTED'
            entry.save(update_fields=['status'])
        self.assertEqual((run.journal_entry.system_source, run.wip_relief.journal_entry.system_source),
                         ('REVENUE_RECOGNITION', 'WIP_RELIEF'))
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            self._utils().reverse(str(run.pk))
        mirror = run.journal_entry.reversals.get()
        self.assertEqual(mirror.status, 'SUBMITTED')
        original = {jl.account_id: (jl.debit, jl.credit) for jl in run.journal_entry.lines.all()}
        mirrored = {jl.account_id: (jl.credit, jl.debit) for jl in mirror.lines.all()}
        self.assertEqual(original, mirrored)
        self.assertTrue(run.wip_relief.journal_entry.reversals.exists())
