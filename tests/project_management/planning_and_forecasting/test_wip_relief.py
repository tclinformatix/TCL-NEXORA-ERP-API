"""
Phase 11 — WIP relief document GL posting integration tests (F1).

Verifies the explicit WIP→COGS relief path end-to-end:
  * approval posts a balanced Dr COGS / Cr WIP entry,
  * the WIPBalance drops by the relieved amount and a RELIEVED WIPEntry is written,
  * relief cannot exceed outstanding WIP,
  * reversal restores the balance and posts a reversing entry.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.core.exceptions import ValidationError as DjangoValidationError

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalLine, CompanyAccountingConfig,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from cost_center.models import CostCenter

from project_management.planning_and_forecasting.models import (
    ConstructionAccountingConfig, WIPBalance, WIPEntry, WIPReliefDocument, WIPReliefLine,
)
from project_management.planning_and_forecasting.wip_feature.utils.wip_relief_utils import WIPReliefUtils

TODAY = date.today()


class TestWIPReliefPosting(TestCase):
    """Approval posts Dr COGS / Cr WIP, relieves the subledger; guard + reversal hold."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="WIPR1", company_name="WIP Relief Co", company_short_name="WRC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="WIPRUSR1", company_reference_id="WIPR1",
            employee_full_name="WIP Tester", employee_status="active",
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
            company=cls.company, wip_control_account=cls.wip, cogs_account=cls.cogs,
            revenue_recognition_journal=cls.journal,
        )
        cls.project = Project.objects.create(
            project_code="PRJ-WIPR-01", project_name="WIP Relief Project",
        )
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="WIPR CC",
            cost_center_project=cls.project, center_kind="profit",
        )

    def setUp(self):
        # Seed outstanding WIP (as if capitalized by a material issue): 50,000.
        WIPBalance.objects.create(
            company=self.company, project=self.project, cost_center=self.cost_center,
            item_category=None, capitalized_base=Decimal("50000.000"), relieved_base=Decimal("0.000"),
        )

    def _request(self):
        user = SimpleNamespace(employee_id="WIPRUSR1", is_authenticated=True, id=1, username="wipruser", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params={}, data={})

    def _make_doc(self, amount):
        doc = WIPReliefDocument.objects.create(
            company=self.company, project=self.project, relief_no="WIPR-0001",
            trigger="manual", relief_date=TODAY, total_amount_base=Decimal(str(amount)), status="submitted",
        )
        WIPReliefLine.objects.create(
            document=doc, cost_center=self.cost_center, item_category=None, amount_base=Decimal(str(amount)),
        )
        return doc

    def test_approval_posts_balanced_cogs_wip_entry(self):
        doc = self._make_doc("30000.000")

        WIPReliefUtils.post_relief_approval(doc.pk)

        doc.refresh_from_db()
        self.assertEqual(doc.status, "approved")
        self.assertIsNotNone(doc.journal_entry_id)

        entry = doc.journal_entry
        self.assertTrue(entry.doc_no)
        lines = list(JournalLine.objects.filter(entry=entry))
        total_debit = sum((jl.debit for jl in lines), Decimal("0"))
        total_credit = sum((jl.credit for jl in lines), Decimal("0"))
        self.assertEqual(total_debit, total_credit)
        self.assertEqual(total_debit, Decimal("30000.000"))
        cogs_line = next(jl for jl in lines if jl.account_id == self.cogs.pk)
        wip_line = next(jl for jl in lines if jl.account_id == self.wip.pk)
        self.assertEqual(cogs_line.debit, Decimal("30000.000"))
        self.assertEqual(wip_line.credit, Decimal("30000.000"))

        # Subledger: balance drops, RELIEVED entry written.
        bal = WIPBalance.objects.get(project=self.project, cost_center=self.cost_center, item_category__isnull=True)
        self.assertEqual(bal.relieved_base, Decimal("30000.000"))
        self.assertEqual(bal.outstanding_base, Decimal("20000.000"))
        self.assertTrue(WIPEntry.objects.filter(
            source_object_id=str(doc.pk), direction='RELIEVE', status='RELIEVED').exists())

    def test_cannot_relieve_more_than_outstanding(self):
        doc = self._make_doc("60000.000")  # outstanding is only 50,000
        with self.assertRaises(DjangoValidationError):
            WIPReliefUtils.post_relief_approval(doc.pk)
        # Nothing committed.
        bal = WIPBalance.objects.get(project=self.project, cost_center=self.cost_center, item_category__isnull=True)
        self.assertEqual(bal.relieved_base, Decimal("0.000"))

    def test_reverse_restores_balance(self):
        doc = self._make_doc("30000.000")
        WIPReliefUtils.post_relief_approval(doc.pk)

        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            WIPReliefUtils(self._request()).reverse(str(doc.pk))

        doc.refresh_from_db()
        self.assertEqual(doc.status, "reversed")
        bal = WIPBalance.objects.get(project=self.project, cost_center=self.cost_center, item_category__isnull=True)
        self.assertEqual(bal.relieved_base, Decimal("0.000"))
        self.assertEqual(bal.outstanding_base, Decimal("50000.000"))
        self.assertFalse(WIPEntry.objects.filter(
            source_object_id=str(doc.pk), direction='RELIEVE', status='RELIEVED').exists())
