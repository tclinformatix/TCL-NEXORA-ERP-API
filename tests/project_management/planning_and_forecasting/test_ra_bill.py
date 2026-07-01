"""
Phase 11 — Subcontractor RA-bill AP posting integration tests (I2).

Certification posts a balanced Dr WIP / Cr AP entry (+ retention / advance / material /
AIT legs) through PostingEngine into the existing AP layer, writes the retention ledger,
recovers the advance, and applies the material recovery — no PO/GRN goods records.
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
from supplier_management.models import Supplier

from project_management.planning_and_forecasting.models import (
    ConstructionAccountingConfig, Contract, SubcontractPackage, SubcontractorRABill,
    AdvancePayment, RetentionLedger, MaterialIssueToSubcontractor,
)
from project_management.planning_and_forecasting.engine_core.construction.ra_bill import compute_ra_bill
from project_management.planning_and_forecasting.construction_billing.ra_bill_utils import RABillUtils

TODAY = date.today()


class TestComputeRABill(TestCase):
    def test_net_payable_formula(self):
        r = compute_ra_bill(100000, escalation=0, material_recovery=10000, retention=5000,
                            advance_recovery=10000, ait=2000, vat=0)
        self.assertEqual(r['net_payable_amount'], Decimal('73000.000'))
        self.assertEqual(r['cost_value'], Decimal('100000.000'))


class TestRABillPosting(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="RA1", company_name="RA Co", company_short_name="RA",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="RAUSR1", company_reference_id="RA1",
            employee_full_name="RA Tester", employee_status="active",
        )
        cls.currency = Currency.objects.create(company=cls.company, code="BDT", name="Taka", symbol="BDT")
        CompanyAccountingConfig.objects.get_or_create(company=cls.company, defaults={'currency': cls.currency})

        def acct(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
            )

        cls.wip = acct("1400", "Subcontract WIP", "ASSET", "DEBIT")
        cls.ap = acct("2000", "Accounts Payable", "LIABILITY", "CREDIT")
        cls.retention_pay = acct("2400", "Retention Payable", "LIABILITY", "CREDIT")
        cls.advance_rec = acct("1600", "SC Advance Recovery", "ASSET", "DEBIT")
        cls.material_rec = acct("1450", "Material Recovery", "ASSET", "DEBIT")
        cls.ait_pay = acct("2500", "AIT Payable", "LIABILITY", "CREDIT")
        cls.vat = acct("2200", "VAT", "LIABILITY", "CREDIT")

        cls.journal = Journal.objects.create(
            company=cls.company, name="Purchase Journal", category="PURCHASE", default_currency=cls.currency,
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
            company=cls.company, wip_control_account=cls.wip, ap_control_account=cls.ap,
            retention_payable_account=cls.retention_pay, advance_recovery_account=cls.advance_rec,
            material_recovery_account=cls.material_rec, ait_payable_account=cls.ait_pay,
            vat_account=cls.vat, ra_bill_journal=cls.journal,
        )
        cls.project = Project.objects.create(project_code="PRJ-RA-01", project_name="RA Project")
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="RA CC", cost_center_project=cls.project, center_kind="profit",
        )
        cls.contract = Contract.objects.create(
            company=cls.company, project=cls.project, contract_no="CON-RA-01", title="RA Contract",
            contract_value=Decimal("1000000.000"), status="active", cost_center=cls.cost_center,
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name="ACME SC", office_address="1 Rd", bank_name="B",
            branch_name="Main", account_name="ACME", account_no="1", bank_routing_no="9",
        )
        cls.package = SubcontractPackage.objects.create(
            company=cls.company, project=cls.project, execution_mode='subcontract', subcontractor=cls.supplier,
            package_no="PKG-RA-1", title="Earthworks", package_value=Decimal("500000.000"),
            retention_pct=Decimal("5"), advance_recovery_pct=Decimal("10"), status='active',
        )

    def _make_ra(self):
        return SubcontractorRABill.objects.create(
            company=self.company, package=self.package, subcontractor=self.supplier, ra_no="RA-001",
            period_from=TODAY, period_to=TODAY, gross_work_value=Decimal("100000.000"),
            escalation_amount=Decimal("0.000"), material_recovery_amount=Decimal("10000.000"),
            retention_amount=Decimal("5000.000"), advance_recovery_amount=Decimal("10000.000"),
            ait_amount=Decimal("2000.000"), vat_amount=Decimal("0.000"),
            net_payable_amount=Decimal("73000.000"), status="submitted",
        )

    def test_certification_posts_balanced_wip_ap_entry(self):
        AdvancePayment.objects.create(
            package=self.package, advance_type="mobilization", advance_amount=Decimal("50000.000"),
            balance=Decimal("50000.000"), status="outstanding",
        )
        mi = MaterialIssueToSubcontractor.objects.create(
            company=self.company, package=self.package, subcontractor=self.supplier,
            issued_qty=Decimal("100.000"), issue_value=Decimal("10000.000"), recovered_value=Decimal("0.000"),
        )
        ra = self._make_ra()

        RABillUtils.post_ra_approval(ra.pk)

        ra.refresh_from_db()
        self.assertEqual(ra.status, "posted_to_ap")
        self.assertIsNotNone(ra.journal_entry_id)

        entry = ra.journal_entry
        self.assertTrue(entry.doc_no)
        lines = {jl.account_id: jl for jl in JournalLine.objects.filter(entry=entry)}
        total_debit = sum((jl.debit for jl in lines.values()), Decimal("0"))
        total_credit = sum((jl.credit for jl in lines.values()), Decimal("0"))
        self.assertEqual(total_debit, total_credit)
        self.assertEqual(total_debit, Decimal("100000.000"))
        self.assertEqual(lines[self.wip.pk].debit, Decimal("100000.000"))
        self.assertEqual(lines[self.ap.pk].credit, Decimal("73000.000"))
        self.assertEqual(lines[self.retention_pay.pk].credit, Decimal("5000.000"))
        self.assertEqual(lines[self.advance_rec.pk].credit, Decimal("10000.000"))
        self.assertEqual(lines[self.material_rec.pk].credit, Decimal("10000.000"))
        self.assertEqual(lines[self.ait_pay.pk].credit, Decimal("2000.000"))

        # Retention ledger written (package side).
        rl = RetentionLedger.objects.get(package=self.package, bill_ref="RA-001")
        self.assertEqual(rl.held_amount, Decimal("5000.000"))

        # Material recovery applied.
        mi.refresh_from_db()
        self.assertEqual(mi.recovered_value, Decimal("10000.000"))

    def test_idempotent_recertify_noop(self):
        ra = self._make_ra()
        RABillUtils.post_ra_approval(ra.pk)
        first = SubcontractorRABill.objects.get(pk=ra.pk).journal_entry_id
        RABillUtils.post_ra_approval(ra.pk)
        self.assertEqual(SubcontractorRABill.objects.get(pk=ra.pk).journal_entry_id, first)
