"""
Stock Adjustment Reason Codes + GL Routing
==========================================
Covers the structured loss/gain taxonomy added to StockAdjustment:

  - a write-off routes its loss leg to the reason-mapped account when one is configured
  - an UNMAPPED reason falls back to ItemCategory.adjustment_account — the behaviour that
    existed before reason codes, so existing companies are unaffected (regression guard)
  - the submit-time guard rejects a loss reason that also writes stock on (and the mirror
    case for FOUND_STOCK), while COUNT_VARIANCE is allowed to mix directions
  - an adjustment spawned from a physical count is tagged COUNT_VARIANCE
  - reversing a reason-routed adjustment nets the mapped account back to zero

The journal service runs for real against the DB (that is the point of these tests); the
signatory layer is bypassed by driving the cascade services directly, mirroring the
Material Issue / cascade suites.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalEntry, JournalLine,
    CompanyAccountingConfig,
)
from cost_center.models import CostCenter
from inventory_management.models import (
    UnitOfMeasure, ItemCategory, ItemSubCategory, Item,
)
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.stock_management.models import (
    WarehouseStockBalance, StockStatus,
)
from inventory_management.stock_adjustment.models import (
    StockAdjustment, StockAdjustmentLineItem, StockAdjustmentStatus,
    StockAdjustmentReason, StockAdjustmentReasonAccount, AdjustmentDirection,
    PhysicalCount, PhysicalCountLineItem,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_service import (
    StockAdjustmentService,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_stock_service import (
    StockAdjustmentStockService,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_journal_service import (
    StockAdjustmentJournalPostingService,
)
from inventory_management.stock_adjustment.utils.reason_account_resolver import (
    ReasonAccountResolver,
)
from procurement.purchase_payable.models import ProcurementAccountingConfig
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# Models validate dates against timezone.now().date() (UTC), not the local date.
TODAY = timezone.now().date()


class ReasonCodeBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="RC99", company_name="Reason Code Co", company_short_name="RCC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="RCUSR01", company_reference_id="RC99",
            employee_full_name="Reason Tester", employee_status="active",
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
        # The generic catch-all loss account — the fallback when a reason is unmapped.
        cls.adjustment_account = Account.objects.create(
            company=cls.company, code="5900", name="Inventory Adjustment", account_type="EXPENSE",
            normal_balance="DEBIT", created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )
        # The reason-specific loss account.
        cls.theft_account = Account.objects.create(
            company=cls.company, code="5820", name="Inventory Loss - Theft", account_type="EXPENSE",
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
            company=cls.company, default_ap_account=cls.ap_account,
            default_grn_journal=cls.journal,
        )
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name="RC Cost Center",
        )

        cls.category = ItemCategory.objects.create(
            company=cls.company, code="RC-CAT-01", name="RC Category",
            inventory_account=cls.inventory_account,
            adjustment_account=cls.adjustment_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="RC Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="RC-SKU-01", sub_category=cls.sub_category,
            name="RC Test Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="RC-WH-01", name="RC Warehouse")

    # ── helpers ────────────────────────────────────────────────────────────────

    def _seed_available(self, qty="100.000", avg="500.000"):
        return WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.warehouse,
            stock_status=StockStatus.AVAILABLE, quantity=Decimal(qty),
            total_value=Decimal(qty) * Decimal(avg), average_unit_cost=Decimal(avg),
        )

    def _make_adjustment(self, reason_code, lines,
                         status=StockAdjustmentStatus.PENDING_APPROVAL):
        """lines: [(direction, qty, unit_cost)]"""
        adjustment = StockAdjustment(
            company=self.company, warehouse=self.warehouse, cost_center=self.cost_center,
            status=status, adjustment_date=TODAY, reason_code=reason_code,
            reason=f"test — {reason_code}", created_by=self.employee,
            last_updated_by=self.employee,
        )
        adjustment.save()
        for idx, (direction, qty, unit_cost) in enumerate(lines, start=1):
            StockAdjustmentLineItem(
                stock_adjustment=adjustment, line_no=idx, item=self.item,
                direction=direction, quantity=Decimal(qty), unit_cost=Decimal(unit_cost),
                created_by=self.employee, last_updated_by=self.employee,
            ).save()
        return adjustment

    def _map_reason(self, reason_code, account):
        return StockAdjustmentReasonAccount.objects.create(
            company=self.company, reason_code=reason_code, gl_account=account,
            created_by=self.employee, last_updated_by=self.employee,
        )

    def _post(self, adjustment):
        """Run the real stock + journal cascade, bypassing the signatory layer."""
        StockAdjustmentStockService().post_adjustment(adjustment, employee=self.employee)
        return StockAdjustmentJournalPostingService().post_adjustment_journal(adjustment)

    def _debit_accounts(self, entry):
        return {l.account_id: l.debit for l in JournalLine.objects.filter(entry=entry, debit__gt=0)}

    def _credit_accounts(self, entry):
        return {l.account_id: l.credit for l in JournalLine.objects.filter(entry=entry, credit__gt=0)}


class TestReasonGLRouting(ReasonCodeBase):

    def test_mapped_reason_routes_loss_to_its_own_account(self):
        self._seed_available("100.000", "500.000")
        self._map_reason(StockAdjustmentReason.THEFT, self.theft_account)

        adjustment = self._make_adjustment(
            StockAdjustmentReason.THEFT, [(AdjustmentDirection.OUT, "20.000", "0")])
        entry, net_value = self._post(adjustment)

        debits = self._debit_accounts(entry)
        credits = self._credit_accounts(entry)
        # 20 @ WAVG 500 = 10,000 to the theft account, relieving inventory.
        self.assertEqual(debits.get(self.theft_account.pk), Decimal("10000.000"))
        self.assertNotIn(self.adjustment_account.pk, debits)
        self.assertEqual(credits.get(self.inventory_account.pk), Decimal("10000.000"))
        self.assertEqual(net_value, Decimal("-10000.000"))

    def test_unmapped_reason_falls_back_to_category_account(self):
        """Regression guard: a company that maps nothing posts exactly as it did before."""
        self._seed_available("100.000", "500.000")

        adjustment = self._make_adjustment(
            StockAdjustmentReason.DAMAGE, [(AdjustmentDirection.OUT, "10.000", "0")])
        entry, _ = self._post(adjustment)

        debits = self._debit_accounts(entry)
        self.assertEqual(debits.get(self.adjustment_account.pk), Decimal("5000.000"))
        self.assertNotIn(self.theft_account.pk, debits)

    def test_inactive_mapping_is_ignored(self):
        self._seed_available("100.000", "500.000")
        mapping = self._map_reason(StockAdjustmentReason.THEFT, self.theft_account)
        mapping.is_active = False
        mapping.save(update_fields=['is_active'])

        adjustment = self._make_adjustment(
            StockAdjustmentReason.THEFT, [(AdjustmentDirection.OUT, "10.000", "0")])
        entry, _ = self._post(adjustment)

        self.assertEqual(
            self._debit_accounts(entry).get(self.adjustment_account.pk), Decimal("5000.000"))

    def test_write_on_credits_the_mapped_gain_account(self):
        self._map_reason(StockAdjustmentReason.FOUND_STOCK, self.theft_account)

        adjustment = self._make_adjustment(
            StockAdjustmentReason.FOUND_STOCK, [(AdjustmentDirection.IN, "10.000", "400.000")])
        entry, net_value = self._post(adjustment)

        self.assertEqual(
            self._debit_accounts(entry).get(self.inventory_account.pk), Decimal("4000.000"))
        self.assertEqual(
            self._credit_accounts(entry).get(self.theft_account.pk), Decimal("4000.000"))
        self.assertEqual(net_value, Decimal("4000.000"))

    def test_missing_both_mapping_and_category_account_is_blocked(self):
        self._seed_available("100.000", "500.000")
        self.category.adjustment_account = None
        self.category.save(update_fields=['adjustment_account'])

        adjustment = self._make_adjustment(
            StockAdjustmentReason.SPOILAGE, [(AdjustmentDirection.OUT, "5.000", "0")])
        StockAdjustmentStockService().post_adjustment(adjustment, employee=self.employee)
        with self.assertRaises(ValidationError) as ctx:
            StockAdjustmentJournalPostingService().post_adjustment_journal(adjustment)
        self.assertIn('Spoilage', str(ctx.exception))

    def test_resolver_prefers_mapping_over_category(self):
        resolver = ReasonAccountResolver()
        self.assertEqual(
            resolver.effective_account(self.company, StockAdjustmentReason.THEFT, self.category),
            self.adjustment_account,
        )
        self._map_reason(StockAdjustmentReason.THEFT, self.theft_account)
        self.assertEqual(
            ReasonAccountResolver().effective_account(
                self.company, StockAdjustmentReason.THEFT, self.category),
            self.theft_account,
        )


class TestReasonDirectionGuard(ReasonCodeBase):

    def test_loss_reason_rejects_a_write_on_line(self):
        adjustment = self._make_adjustment(
            StockAdjustmentReason.THEFT,
            [(AdjustmentDirection.OUT, "5.000", "0"), (AdjustmentDirection.IN, "5.000", "100.000")],
            status=StockAdjustmentStatus.DRAFT,
        )
        with self.assertRaises(ValidationError) as ctx:
            StockAdjustmentService().submit_for_approval(adjustment, self.employee)
        self.assertIn('cannot write stock on', str(ctx.exception))

    def test_found_stock_rejects_a_write_off_line(self):
        adjustment = self._make_adjustment(
            StockAdjustmentReason.FOUND_STOCK,
            [(AdjustmentDirection.IN, "5.000", "100.000"), (AdjustmentDirection.OUT, "5.000", "0")],
            status=StockAdjustmentStatus.DRAFT,
        )
        with self.assertRaises(ValidationError) as ctx:
            StockAdjustmentService().submit_for_approval(adjustment, self.employee)
        self.assertIn('cannot write stock off', str(ctx.exception))

    def test_count_variance_may_mix_directions(self):
        """A physical count legitimately produces overs and shorts on one document."""
        adjustment = self._make_adjustment(
            StockAdjustmentReason.COUNT_VARIANCE,
            [(AdjustmentDirection.OUT, "5.000", "0"), (AdjustmentDirection.IN, "5.000", "100.000")],
            status=StockAdjustmentStatus.DRAFT,
        )
        # No signatory engine exists in the test DB, so the guard passing is proved by the
        # failure happening later (at engine lookup) rather than as a ValidationError here.
        try:
            StockAdjustmentService().submit_for_approval(adjustment, self.employee)
        except ValidationError as e:
            self.fail(f'COUNT_VARIANCE should allow mixed directions, got: {e}')
        except Exception:
            pass  # signatory engine missing — the direction guard already passed


class TestPhysicalCountReasonTagging(ReasonCodeBase):

    def test_generated_adjustment_is_tagged_count_variance(self):
        self._seed_available("100.000", "500.000")
        count = PhysicalCount(
            company=self.company, warehouse=self.warehouse, count_date=TODAY,
            counted_by=self.employee, created_by=self.employee, last_updated_by=self.employee,
        )
        count.save()
        PhysicalCountLineItem(
            physical_count=count, line_no=1, item=self.item,
            counted_quantity=Decimal("90.000"), system_quantity=Decimal("100.000"),
            variance=Decimal("-10.000"),
        ).save()

        # Mirrors PhysicalCountUtils.generate_adjustment without the request plumbing.
        adjustment = StockAdjustment(
            company=count.company, warehouse=count.warehouse, cost_center=self.cost_center,
            physical_count=count, status=StockAdjustmentStatus.DRAFT, adjustment_date=TODAY,
            reason_code=StockAdjustmentReason.COUNT_VARIANCE,
            reason=f'Physical count variance — {count.count_no}',
            created_by=self.employee, last_updated_by=self.employee,
        )
        adjustment.save()

        adjustment.refresh_from_db()
        self.assertEqual(adjustment.reason_code, StockAdjustmentReason.COUNT_VARIANCE)
        self.assertFalse(adjustment.is_loss_reason)


class TestReasonRoutedReversal(ReasonCodeBase):

    def test_reversal_nets_the_mapped_account_to_zero(self):
        self._seed_available("100.000", "500.000")
        self._map_reason(StockAdjustmentReason.THEFT, self.theft_account)

        adjustment = self._make_adjustment(
            StockAdjustmentReason.THEFT, [(AdjustmentDirection.OUT, "20.000", "0")])
        entry, net_value = self._post(adjustment)
        # The voucher waits in the approval queue; Finance posts it before the reversal.
        self.assertEqual(entry.status, 'SUBMITTED')
        JournalEntry.objects.filter(pk=entry.pk).update(status='POSTED')
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.APPROVED, journal_entry=entry,
            adjustment_value_base=net_value, approved_by=self.employee,
            approved_at=timezone.now(),
        )
        adjustment.refresh_from_db()

        StockAdjustmentService().reverse(adjustment, self.employee, 'test reversal')

        # Every line touching the theft account across the original + its reversal must net
        # to zero, otherwise the write-off is double-counted in the loss figures.
        theft_lines = JournalLine.objects.filter(account=self.theft_account)
        net = sum((l.debit or Decimal('0')) - (l.credit or Decimal('0')) for l in theft_lines)
        self.assertEqual(net, Decimal('0'))

        adjustment.refresh_from_db()
        self.assertTrue(adjustment.is_reversed)
        balance = WarehouseStockBalance.objects.get(
            item=self.item, warehouse=self.warehouse, bin=None,
            stock_status=StockStatus.AVAILABLE)
        self.assertEqual(balance.quantity, Decimal("100.000"))

    def test_reversal_before_posting_archives_the_voucher(self):
        """An unposted voucher is withdrawn and archived, never reversed into the GL."""
        self._seed_available("100.000", "500.000")
        self._map_reason(StockAdjustmentReason.THEFT, self.theft_account)

        adjustment = self._make_adjustment(
            StockAdjustmentReason.THEFT, [(AdjustmentDirection.OUT, "20.000", "0")])
        entry, net_value = self._post(adjustment)
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.APPROVED, journal_entry=entry,
            adjustment_value_base=net_value, approved_by=self.employee,
            approved_at=timezone.now(),
        )
        adjustment.refresh_from_db()

        StockAdjustmentService().reverse(adjustment, self.employee, 'test reversal')

        entry.refresh_from_db()
        self.assertEqual(entry.status, 'ARCHIVED')
        self.assertFalse(JournalEntry.objects.filter(reversal_of=entry).exists())
        adjustment.refresh_from_db()
        self.assertTrue(adjustment.is_reversed)
