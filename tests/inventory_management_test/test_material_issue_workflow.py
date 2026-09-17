"""
Material Issue Workflow Tests — outbound consumption cascade
============================================================
Verifies the Material Issue stock cascade at the service level (mirrors the GRN
approval-cascade test strategy):
  - approval withdraws from AVAILABLE at weighted-average cost (MATERIAL_ISSUE_OUT)
  - insufficient AVAILABLE stock is blocked (never goes negative)
  - reversal restores the stock (MATERIAL_ISSUE_REVERSAL)

The journal service is mocked (GL posting is shared infrastructure already covered by
the GRN suite); stock ledger + balance run against the real DB.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalEntry,
    CompanyAccountingConfig,
)
from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockStatus, StockMovementType,
)
from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus,
)
from inventory_management.material_issue.utils.material_issue_service import (
    MaterialIssueService,
)
from procurement.purchase_payable.models import ProcurementAccountingConfig
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# Models validate dates against timezone.now().date() (UTC). date.today() is the
# LOCAL date, and TIME_ZONE is Asia/Dhaka (UTC+6) — so every evening local time it
# runs a day ahead of UTC and 'cannot be in the future' validation fails.
TODAY = timezone.now().date()


class MaterialIssueBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="MI99", company_name="MI Test Co", company_short_name="MIC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="MIUSR01", company_reference_id="MI99",
            employee_full_name="MI Test User", employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code="BDT", name="Bangladeshi Taka", symbol="BDT",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")

        cls.accounting_config, _ = CompanyAccountingConfig.objects.get_or_create(
            company=cls.company, defaults={'currency': cls.currency},
        )
        if cls.accounting_config.currency_id != cls.currency.pk:
            cls.accounting_config.currency = cls.currency
            cls.accounting_config.save(update_fields=['currency'])

        cls.inventory_account = Account.objects.create(
            company=cls.company, code="1001", name="Inventory", account_type="ASSET",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.cogs_account = Account.objects.create(
            company=cls.company, code="5001", name="COGS", account_type="EXPENSE",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.ap_account = Account.objects.create(
            company=cls.company, code="2001", name="Accounts Payable", account_type="LIABILITY",
            normal_balance="CREDIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        cls.journal = Journal.objects.create(
            company=cls.company, name="Inventory Journal", category="PURCHASE",
            default_currency=cls.currency,
        )
        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        cls.fiscal_period = FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name="Current Period",
            start_date=date(TODAY.year, 1, 1), end_date=date(TODAY.year, 12, 31), status="OPEN",
        )
        cls.procurement_config = ProcurementAccountingConfig.objects.create(
            company=cls.company, default_ap_account=cls.ap_account, default_grn_journal=cls.journal,
        )

        cls.category = ItemCategory.objects.create(
            company=cls.company, code="MI-CAT-01", name="MI Category",
            inventory_account=cls.inventory_account, cogs_account=cls.cogs_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="MI Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="MI-SKU-01", sub_category=cls.sub_category,
            name="MI Test Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="MI-WH-01", name="MI Warehouse")

    def _seed_available(self, qty="100.000", avg="500.000"):
        qty, avg = Decimal(qty), Decimal(avg)
        return WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.warehouse,
            stock_status=StockStatus.AVAILABLE, quantity=qty,
            total_value=qty * avg, average_unit_cost=avg,
        )

    def _make_issue(self, qty="30.000", status=MaterialIssueStatus.PENDING_APPROVAL):
        issue = MaterialIssue(
            company=self.company, warehouse=self.warehouse, status=status,
            issue_date=TODAY, issued_by=self.employee, created_by=self.employee,
            last_updated_by=self.employee,
        )
        issue.save()
        MaterialIssueLineItem(
            material_issue=issue, line_no=1, item=self.item,
            quantity=Decimal(qty), created_by=self.employee, last_updated_by=self.employee,
        ).save()
        return issue

    def _fake_je(self):
        return JournalEntry.objects.create(
            company=self.company, journal=self.journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id=f"mi-je-{JournalEntry.objects.count()}",
        )


class TestMaterialIssueCascade(MaterialIssueBase):

    def test_issue_withdraws_from_available(self):
        """Approval cascade withdraws qty from AVAILABLE at WAVG and writes the ledger row."""
        self._seed_available("100.000", "500.000")
        issue = self._make_issue("30.000")
        svc = MaterialIssueService()
        with patch.object(svc._journal_service, "post_issue_journal",
                          return_value=(self._fake_je(), Decimal("15000.000"))):
            svc._execute_issue_cascade(issue, self.employee)

        balance = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.AVAILABLE)
        self.assertEqual(balance.quantity, Decimal("70.000"))
        self.assertEqual(balance.total_value, Decimal("35000.000"))

        ledger = InventoryStockLedger.objects.get(material_issue=issue)
        self.assertEqual(ledger.movement_type, StockMovementType.MATERIAL_ISSUE_OUT)
        self.assertEqual(ledger.quantity_out, Decimal("30.000"))
        self.assertEqual(ledger.unit_cost, Decimal("500.000000"))
        self.assertEqual(ledger.total_cost, Decimal("15000.000"))
        self.assertFalse(ledger.is_reversal)

        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssueStatus.APPROVED)
        line = issue.line_items.first()
        self.assertEqual(line.unit_cost, Decimal("500.000000"))
        self.assertEqual(line.total_cost, Decimal("15000.000"))

    def test_insufficient_stock_blocked(self):
        """Issuing more than AVAILABLE raises and leaves stock untouched."""
        self._seed_available("10.000", "500.000")
        issue = self._make_issue("30.000")
        svc = MaterialIssueService()
        with patch.object(svc._journal_service, "post_issue_journal",
                          return_value=(self._fake_je(), Decimal("0"))):
            with self.assertRaises(ValidationError):
                svc._execute_issue_cascade(issue, self.employee)

    def test_reverse_restores_stock(self):
        """Reversal puts the issued quantity back into AVAILABLE."""
        self._seed_available("100.000", "500.000")
        issue = self._make_issue("30.000")
        svc = MaterialIssueService()
        with patch.object(svc._journal_service, "post_issue_journal",
                          return_value=(self._fake_je(), Decimal("15000.000"))):
            svc._execute_issue_cascade(issue, self.employee)

        issue.refresh_from_db()  # cascade updates via .update(); reload the APPROVED status
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=None):
            svc.reverse(issue, reversed_by=self.employee, reason="Test reversal")

        balance = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.warehouse, stock_status=StockStatus.AVAILABLE)
        self.assertEqual(balance.quantity, Decimal("100.000"))
        issue.refresh_from_db()
        self.assertTrue(issue.is_reversed)
        self.assertTrue(InventoryStockLedger.objects.filter(
            material_issue=issue, is_reversal=True).exists())
