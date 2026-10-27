"""
Phase 11 — Interim Payment Certificate (IPC) GL posting integration tests.

Verifies the client-billing posting path end-to-end on a real PostingEngine entry:
  * compute_ipc math (engine unit).
  * certification posts a balanced  Dr AR / Cr Revenue (+ retention / advance) entry,
    marks the IPC certified, writes the retention ledger, and recovers the advance.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalLine, CompanyAccountingConfig,
)
from accounting.bank_management.models import Bank, BankAccount, TreasuryAccountingConfig
from accounting.receipt_management.models import Receipt, ReceiptStatus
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
        cls.ait_recv = acct("1300", "AIT/TDS Receivable", "ASSET", "DEBIT")
        cls.bank_gl = acct("1000", "Bank", "ASSET", "DEBIT")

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
            vat_account=cls.vat, ait_receivable_account=cls.ait_recv, ipc_journal=cls.journal,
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
            client_name="Acme Client Ltd",
        )

        # Treasury/bank fixtures for the real-Receipt collection path.
        cls.bank_journal = Journal.objects.create(
            company=cls.company, name="Bank Journal", category="BANK", default_currency=cls.currency,
        )
        cls.bank = Bank.objects.create(
            company=cls.company, name="Test Bank", short_name="TB", created_by=cls.employee,
        )
        cls.bank_account = BankAccount.objects.create(
            bank=cls.bank, company=cls.company, tagged_ledger_account=cls.bank_gl, currency=cls.currency,
            branch_name="Main", account_number="0001234567", account_type="current_account",
            address="1 Test St", city="Dhaka", zip_code="1207", created_by=cls.employee,
        )
        TreasuryAccountingConfig.objects.create(
            company=cls.company, receipt_journal=cls.bank_journal, default_cost_center=cls.cost_center,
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

    def test_voucher_is_a_routed_system_voucher_locked_against_edits(self):
        """F-1: the IPC voucher goes to Finance like every other system voucher, not left loose."""
        from accounting.journal.util_funcs.system_voucher_workflow import is_locked_system_voucher
        ipc = self._make_ipc()
        with patch('accounting.payroll_accounting.utils.voucher_approval.route_for_approval',
                   return_value={'routed': True, 'reason': 'test', 'layers': 1}) as route:
            IPCUtils.post_ipc_approval(ipc.pk)
        entry = InterimPaymentCertificate.objects.get(pk=ipc.pk).journal_entry
        self.assertEqual((entry.status, entry.system_source, entry.is_system_generated), ('SUBMITTED', 'IPC', True))
        self.assertTrue(is_locked_system_voucher(entry))
        route.assert_called_once()

    def test_customer_lines_are_tagged_with_the_contract_customer(self):
        """F-2: receivable, retention and advance lines carry the client's CUSTOMER party."""
        from customer_management.models import Customer
        from customer_management.utils.customer_ledger import customer_entity, ledger_balance
        customer = Customer.objects.create(company=self.company, customer_name="Acme Client Ltd")
        Contract.objects.filter(pk=self.contract.pk).update(customer=customer)
        ipc = self._make_ipc()
        IPCUtils.post_ipc_approval(ipc.pk)
        entry = InterimPaymentCertificate.objects.get(pk=ipc.pk).journal_entry
        entity = customer_entity(customer)
        tagged = {jl.account_id for jl in entry.lines.filter(subsidiary_entity=entity)}
        self.assertEqual(tagged, {self.ar.pk, self.retention_recv.pk, self.advance_recv.pk})
        self.assertFalse(entry.lines.filter(account=self.revenue, subsidiary_entity__isnull=False).exists())
        self.assertEqual(ledger_balance(customer), Decimal("105000.000"))

    def test_backfill_links_contracts_and_tags_old_ipc_lines(self):
        from io import StringIO
        from django.core.management import call_command
        from customer_management.models import Customer
        from customer_management.utils.customer_ledger import ledger_balance
        ipc = self._make_ipc()
        IPCUtils.post_ipc_approval(ipc.pk)  # certified before the contract had a customer
        customer = Customer.objects.create(company=self.company, customer_name="ACME CLIENT LTD")

        out = StringIO()
        call_command('backfill_ipc_customer_tags', stdout=out)
        self.assertIn('Dry run', out.getvalue())
        self.assertIn('3 IPC line(s) tagged', out.getvalue())
        self.contract.refresh_from_db()
        self.assertIsNone(self.contract.customer_id)
        self.assertEqual(ledger_balance(customer), Decimal("0"))

        call_command('backfill_ipc_customer_tags', '--apply', '--company', str(self.company.pk), stdout=StringIO())
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.customer, customer)
        self.assertEqual(ledger_balance(customer), Decimal("105000.000"))

    def test_backfill_reports_ambiguous_and_unmatched_clients(self):
        from io import StringIO
        from django.core.management import call_command
        from customer_management.models import Customer
        Customer.objects.create(company=self.company, customer_name="Acme Client Ltd")
        Customer.objects.create(company=self.company, customer_name="Acme Holdings", trade_name="Acme Client Ltd")
        other = Contract.objects.create(
            company=self.company, project=self.project, contract_no="CON-IPC-02", title="Other",
            contract_value=Decimal("1"), status="active", cost_center=self.cost_center, client_name="Nobody")
        out = StringIO()
        call_command('backfill_ipc_customer_tags', stdout=out)
        self.assertIn('Several customers match, link by hand: CON-IPC-01', out.getvalue())
        self.assertIn(f'No customer matches: {other.contract_no}', out.getvalue())

    def test_client_withheld_tax_posts_ait_receivable_and_balances(self):
        """tax_amount is debited to AIT/TDS receivable so the entry self-balances net of withholding."""
        ipc = InterimPaymentCertificate.objects.create(
            company=self.company, contract=self.contract, ipc_no="IPC-TAX",
            period_from=TODAY, period_to=TODAY,
            gross_work_value=Decimal("100000.000"), escalation_amount=Decimal("0.000"),
            retention_amount=Decimal("5000.000"), advance_recovery_amount=Decimal("0.000"),
            tax_amount=Decimal("7000.000"), vat_amount=Decimal("0.000"),
            # net = 100000 - 5000 - 7000 = 88000
            net_certified_amount=Decimal("88000.000"), status="submitted",
        )

        IPCUtils.post_ipc_approval(ipc.pk)

        ipc.refresh_from_db()
        entry = ipc.journal_entry
        lines = {jl.account_id: jl for jl in JournalLine.objects.filter(entry=entry)}
        total_debit = sum((jl.debit for jl in lines.values()), Decimal("0"))
        total_credit = sum((jl.credit for jl in lines.values()), Decimal("0"))
        self.assertEqual(total_debit, total_credit)
        self.assertEqual(lines[self.ar.pk].debit, Decimal("88000.000"))
        self.assertEqual(lines[self.retention_recv.pk].debit, Decimal("5000.000"))
        self.assertEqual(lines[self.ait_recv.pk].debit, Decimal("7000.000"))
        self.assertEqual(lines[self.revenue.pk].credit, Decimal("100000.000"))

    def _request(self):
        user = SimpleNamespace(employee_id="IPCUSR01", is_authenticated=True,
                               id=1, username="ipcuser", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params={}, data={})

    def test_post_receipt_creates_and_posts_real_receipt(self):
        """post_receipt builds, approves and posts a real Receipt (Dr Bank / Cr AR), linked to the IPC."""
        ipc = self._make_ipc()
        IPCUtils.post_ipc_approval(ipc.pk)  # certify first (net = 90000)

        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            utils = IPCUtils(self._request())
            result = utils.post_receipt(str(ipc.pk), {
                'bank_account': str(self.bank_account.pk),
                'receipt_date': TODAY.isoformat(),
                'receipt_method': 'EFT',
            })

        ipc.refresh_from_db()
        self.assertEqual(ipc.status, "received")
        self.assertIsNotNone(ipc.client_receipt_id)
        self.assertEqual(ipc.receipt_ref, ipc.client_receipt.receipt_no)

        receipt = ipc.client_receipt
        self.assertEqual(receipt.status, ReceiptStatus.POSTED)
        self.assertEqual(receipt.amount, Decimal("90000.000"))
        self.assertIsNotNone(receipt.journal_entry_id)

        # Receipt GL: Dr Bank 90000 / Cr AR 90000.
        rlines = {jl.account_id: jl for jl in JournalLine.objects.filter(entry=receipt.journal_entry)}
        self.assertEqual(rlines[self.bank_gl.pk].debit, Decimal("90000.000"))
        self.assertEqual(rlines[self.ar.pk].credit, Decimal("90000.000"))

        # Allocated to this IPC.
        alloc = receipt.allocations.first()
        self.assertEqual(alloc.reference, ipc.ipc_no)
        self.assertEqual(alloc.allocated_amount, Decimal("90000.000"))

    def test_post_receipt_blocks_double_receipt(self):
        ipc = self._make_ipc()
        IPCUtils.post_ipc_approval(ipc.pk)
        with patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
            return_value=(self.company, [self.company]),
        ):
            utils = IPCUtils(self._request())
            payload = {'bank_account': str(self.bank_account.pk), 'receipt_date': TODAY.isoformat()}
            utils.post_receipt(str(ipc.pk), payload)
            from django.core.exceptions import ValidationError as DjVE
            with self.assertRaises(DjVE):
                utils.post_receipt(str(ipc.pk), payload)
