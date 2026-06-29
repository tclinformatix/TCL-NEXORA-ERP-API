"""
Phase 11 — Interim Payment Certificate (IPC) GL posting integration tests.

Verifies the client-billing posting path end-to-end on a real PostingEngine entry:
  * compute_ipc math (engine unit).
  * certification posts a balanced  Dr AR / Cr Revenue (+ retention / advance) entry,
    marks the IPC certified, writes the retention ledger, and recovers the advance.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalLine, CompanyAccountingConfig,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from cost_center.models import CostCenter

from project_management.planning_and_forecasting.models import (
    ConstructionAccountingConfig, Contract, AdvancePayment, RetentionLedger,
    InterimPaymentCertificate,
)
from project_management.planning_and_forecasting.engine_core.construction.ipc import compute_ipc
from project_management.planning_and_forecasting.construction_billing.ipc_utils import IPCUtils

TODAY = date.today()


class TestComputeIPC(TestCase):
    """Pure-function IPC math."""

    def test_net_certified_formula(self):
        r = compute_ipc(100000, escalation=5000, retention=5000, advance_recovery=10000, vat=0)
        self.assertEqual(r['revenue_value'], Decimal('105000.000'))
        self.assertEqual(r['net_certified_amount'], Decimal('90000.000'))

    def test_vat_adds_to_net(self):
        r = compute_ipc(100000, vat=15000)
        self.assertEqual(r['net_certified_amount'], Decimal('115000.000'))


class TestIPCPosting(TestCase):
    """Certification posts a balanced Dr AR / Cr Revenue entry + ledgers."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="IPC99", company_name="IPC Test Co", company_short_name="IPC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="IPCUSR01", company_reference_id="IPC99",
            employee_full_name="IPC Tester", employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code="BDT", name="Taka", symbol="BDT",
        )
        CompanyAccountingConfig.objects.get_or_create(
            company=cls.company, defaults={'currency': cls.currency},
        )

        def acct(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
            )

        cls.ar = acct("1100", "Accounts Receivable", "ASSET", "DEBIT")
        cls.retention_recv = acct("1200", "Retention Receivable", "ASSET", "DEBIT")
        cls.revenue = acct("7100", "Contract Revenue", "REVENUE", "CREDIT")
        cls.advance_recv = acct("2100", "Advance Received", "LIABILITY", "CREDIT")
        cls.vat = acct("2200", "VAT Payable", "LIABILITY", "CREDIT")

        cls.journal = Journal.objects.create(
            company=cls.company, name="Sales Journal", category="SALES", default_currency=cls.currency,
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
            company=cls.company, ar_account=cls.ar, revenue_account=cls.revenue,
            retention_receivable_account=cls.retention_recv, advance_received_account=cls.advance_recv,
            vat_account=cls.vat, ipc_journal=cls.journal,
        )
        cls.project = Project.objects.create(project_code="PRJ-IPC-01", project_name="IPC Project")
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="IPC Project CC",
            cost_center_project=cls.project, center_kind="profit",
        )
        cls.contract = Contract.objects.create(
            company=cls.company, project=cls.project, contract_no="CON-IPC-01", title="IPC Contract",
            contract_value=Decimal("1000000.000"), retention_pct=Decimal("5"),
            advance_recovery_pct=Decimal("10"), status="active", cost_center=cls.cost_center,
        )

    def _make_ipc(self):
        return InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-001",
            period_from=TODAY, period_to=TODAY,
            gross_work_value=Decimal("100000.000"), escalation_amount=Decimal("5000.000"),
            retention_amount=Decimal("5000.000"), advance_recovery_amount=Decimal("10000.000"),
            vat_amount=Decimal("0.000"), net_certified_amount=Decimal("90000.000"),
            status="submitted",
        )

    def test_certification_posts_balanced_ar_revenue_entry(self):
        advance = AdvancePayment.objects.create(
            contract=self.contract, advance_type="mobilization",
            advance_amount=Decimal("100000.000"), balance=Decimal("100000.000"), status="outstanding",
        )
        ipc = self._make_ipc()

        IPCUtils.post_ipc_approval(ipc.pk)

        ipc.refresh_from_db()
        self.assertEqual(ipc.status, "certified")
        self.assertIsNotNone(ipc.journal_entry_id)
        self.assertIsNotNone(ipc.certified_at)

        entry = ipc.journal_entry
        # post_entry(create=True) validates (period/balance/COA/subledger) and assigns a doc_no;
        # final POSTED status is a separate finalization step (same convention as material-issue).
        self.assertTrue(entry.doc_no)
        lines = {jl.account_id: jl for jl in JournalLine.objects.filter(entry=entry)}
        total_debit = sum((jl.debit for jl in lines.values()), Decimal("0"))
        total_credit = sum((jl.credit for jl in lines.values()), Decimal("0"))
        self.assertEqual(total_debit, total_credit)
        self.assertEqual(total_debit, Decimal("105000.000"))
        self.assertEqual(lines[self.ar.pk].debit, Decimal("90000.000"))
        self.assertEqual(lines[self.retention_recv.pk].debit, Decimal("5000.000"))
        self.assertEqual(lines[self.advance_recv.pk].debit, Decimal("10000.000"))
        self.assertEqual(lines[self.revenue.pk].credit, Decimal("105000.000"))

        # Retention ledger written.
        rl = RetentionLedger.objects.get(contract=self.contract, bill_ref="IPC-001")
        self.assertEqual(rl.held_amount, Decimal("5000.000"))
        self.assertEqual(rl.balance, Decimal("5000.000"))

        # Advance recovered.
        advance.refresh_from_db()
        self.assertEqual(advance.balance, Decimal("90000.000"))
        self.assertEqual(advance.status, "partially_recovered")

    def test_idempotent_recertify_noop(self):
        ipc = self._make_ipc()
        IPCUtils.post_ipc_approval(ipc.pk)
        first_entry = InterimPaymentCertificate.objects.get(pk=ipc.pk).journal_entry_id
        IPCUtils.post_ipc_approval(ipc.pk)  # already certified → no second posting
        self.assertEqual(InterimPaymentCertificate.objects.get(pk=ipc.pk).journal_entry_id, first_entry)
