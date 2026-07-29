"""
Inventory ↔ GL reconciliation tests
===================================
Each variance bucket is seeded deliberately and asserted individually, then the
invariant the whole feature rests on is checked:

    explained_total + residual == gross_variance

That has to hold by construction, not by luck — if a bucket ever double-counts or
misses value, the residual silently absorbs it and a broken posting path looks like a
clean reconciliation. Every test below that seeds a bucket also re-asserts it.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from accounting.models import (
    Account, Currency, FiscalPeriod, FiscalYear, Journal, JournalEntry, JournalLine,
)
from inventory_management.gl_reconciliation.models import (
    InventoryControlAccount, InventoryGLReconciliation, ReconciliationStatus,
    RoutedDocumentType, VarianceBucket,
)
from inventory_management.gl_reconciliation.utils.control_account_registry import (
    ControlAccountRegistry,
)
from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
    InventoryReconciliationService,
)
from inventory_management.gl_reconciliation.utils.subledger_valuation_service import (
    SubledgerValuationService,
)
from inventory_management.gl_reconciliation.utils.variance_decomposition_service import (
    VarianceDecompositionService,
)
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)
from inventory_management.stock_management.utils.stock_movement_service import (
    StockMovementService,
)
from inventory_management.warehouse_management.models import Warehouse
from cost_center.models import CostCenter, CostCenterType
from project_management.models import Project, ProjectType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

# Models validate against timezone.now().date() (UTC); TIME_ZONE is Asia/Dhaka, so
# date.today() runs a day ahead every evening. Mirrors test_stock_movement_cascades.
TODAY = timezone.now().date()
_ZERO = Decimal('0')


class ReconciliationBase(TestCase):

    @classmethod
    def _account(cls, code, name, account_type="ASSET", normal_balance="DEBIT"):
        return Account.objects.create(
            company=cls.company, code=code, name=name,
            account_type=account_type, normal_balance=normal_balance,
            created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
        )

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="REC1", company_name="Recon Co", company_short_name="REC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="RECUSR1", company_reference_id="REC1",
            employee_full_name="Reconciler", employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code="BDT", name="Bangladeshi Taka", symbol="BDT",
        )
        cls.inventory_account = cls._account("1300", "Inventory Control")
        cls.other_account = cls._account("1301", "Old Inventory Control")
        cls.contra_account = cls._account(
            "5100", "Cost of Goods Sold", account_type="EXPENSE")

        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="REC-CAT", name="Recon Cat",
            inventory_account=cls.inventory_account,
        )
        cls.sub = ItemSubCategory.objects.create(category=cls.category, name="Recon Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="REC-SKU", sub_category=cls.sub, name="Recon Item",
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="REC-WH", name="Recon WH")

        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company,
            start_date=TODAY - timedelta(days=180), end_date=TODAY + timedelta(days=180),
            is_active=True, is_closed=False,
        )
        cls.period = FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name="Recon Period",
            start_date=TODAY - timedelta(days=15), end_date=TODAY + timedelta(days=15),
            status='OPEN',
        )
        cls.journal = Journal.objects.create(
            company=cls.company, name="Recon Journal", category="PURCHASE",
            default_currency=cls.currency,
        )
        # JournalLine.cost_center is NOT NULL, so every voucher fixture needs one.
        cls.project_type = ProjectType.objects.create(company=cls.company, type_name="Recon Type")
        cls.project = Project.objects.create(
            project_code="PRJ-REC-01", project_name="Recon Project",
            project_type=cls.project_type,
        )
        cls.cost_center = CostCenter.objects.create(
            cost_center_type=CostCenterType.objects.create(
                company=cls.company, type_name="Recon CC Type"),
            cost_center_name="Recon CC", cost_center_project=cls.project,
        )

    def setUp(self):
        super().setUp()
        self.registry = ControlAccountRegistry()
        self.valuation = SubledgerValuationService()
        self.decomposition = VarianceDecompositionService()
        self.service = InventoryReconciliationService()
        InventoryControlAccount.objects.create(
            company=self.company, account=self.inventory_account, is_active=True,
        )

    # ── fixtures ───────────────────────────────────────────────────────────────

    def receive_stock(self, qty="10.000", unit_cost="100.000", journal_entry=None,
                      date=None):
        """A receipt into AVAILABLE, optionally linked to a voucher."""
        ledger, _cost = StockMovementService().apply_in(
            company=self.company, item=self.item, warehouse=self.warehouse,
            movement_type=StockMovementType.PURCHASE_RECEIPT,
            date=date or TODAY, quantity=Decimal(qty), unit_cost=Decimal(unit_cost),
            employee=self.employee,
        )
        if journal_entry is not None:
            InventoryStockLedger.objects.filter(pk=ledger.pk).update(
                journal_entry=journal_entry)
            ledger.refresh_from_db()
        return ledger

    def make_voucher(self, account, debit=_ZERO, credit=_ZERO, status='POSTED',
                     source_model=None, date=None, doc_no=None):
        """A journal entry with one line, optionally attributed to a source document."""
        ct = ContentType.objects.get_for_model(source_model) if source_model else None
        entry = JournalEntry.objects.create(
            company=self.company, journal=self.journal, date=date or TODAY,
            period=self.period, currency=self.currency, status=status,
            doc_no=doc_no or f'REC-{JournalEntry.objects.count() + 1:04d}',
            external_model_content_type=ct,
            external_id=(f'ext-{JournalEntry.objects.count() + 1}' if ct else None),
        )
        JournalLine.objects.create(
            entry=entry, line_no=1, account=account, cost_center=self.cost_center,
            debit=Decimal(debit), credit=Decimal(credit),
        )
        return entry

    # ── assertions ─────────────────────────────────────────────────────────────

    def assert_invariant(self, result):
        """explained + residual must reconstruct the gross variance exactly."""
        explained = sum(
            (b['amount'] for b in result['buckets']
             if not b['is_diagnostic'] and not b['is_residual']), _ZERO,
        )
        residual = next(b['amount'] for b in result['buckets'] if b['is_residual'])
        self.assertEqual(
            explained + residual, result['figures']['gross_variance'],
            'Decomposition is not exhaustive — a bucket is double-counting or missing value.',
        )

    def bucket(self, result, name):
        return next(b for b in result['buckets'] if b['bucket'] == name)


class TestCleanReconciliation(ReconciliationBase):

    def test_receipt_with_posted_voucher_ties_out(self):
        entry = self.make_voucher(self.inventory_account, debit="1000.000")
        self.receive_stock("10.000", "100.000", journal_entry=entry)

        result = self.decomposition.decompose(self.company.pk)
        figures = result['figures']

        self.assertEqual(figures['ledger_value'], Decimal('1000.000'))
        self.assertEqual(figures['balance_value'], Decimal('1000.000'))
        self.assertEqual(figures['gl_value'], Decimal('1000.000'))
        self.assertEqual(figures['gross_variance'], _ZERO)
        self.assertEqual(figures['residual_variance'], _ZERO)
        self.assertTrue(figures['is_reconciled'])
        self.assert_invariant(result)

    def test_no_activity_reconciles(self):
        result = self.decomposition.decompose(self.company.pk)
        self.assertTrue(result['figures']['is_reconciled'])
        self.assert_invariant(result)


class TestVarianceBuckets(ReconciliationBase):

    def test_unposted_voucher_is_attributed(self):
        entry = self.make_voucher(self.inventory_account, debit="1000.000", status='SUBMITTED')
        self.receive_stock("10.000", "100.000", journal_entry=entry)

        result = self.decomposition.decompose(self.company.pk)
        bucket = self.bucket(result, VarianceBucket.UNPOSTED_VOUCHER)

        # Stock is in the ledger, the voucher is not in the GL — the whole receipt.
        self.assertEqual(bucket['amount'], Decimal('1000.000'))
        self.assertEqual(result['figures']['gl_value'], _ZERO)
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)

    def test_stock_without_voucher_is_attributed(self):
        self.receive_stock("5.000", "200.000")  # no journal_entry at all

        result = self.decomposition.decompose(self.company.pk)
        bucket = self.bucket(result, VarianceBucket.STOCK_WITHOUT_VOUCHER)

        self.assertEqual(bucket['amount'], Decimal('1000.000'))
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)

    def test_manual_journal_to_control_account_is_attributed(self):
        """The most common real cause: someone posts a JV straight to inventory."""
        self.make_voucher(self.inventory_account, debit="750.000")  # no source document

        result = self.decomposition.decompose(self.company.pk)
        bucket = self.bucket(result, VarianceBucket.VOUCHER_WITHOUT_STOCK)

        # GL moved without stock, so the gap is negative and the bucket cancels it.
        self.assertEqual(result['figures']['gross_variance'], Decimal('-750.000'))
        self.assertEqual(bucket['amount'], Decimal('-750.000'))
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)

    def test_repointed_category_account_is_attributed(self):
        """
        A category's inventory_account was changed; the old account still holds the
        posting. Without the registry catching it, this is an unexplainable gap.
        """
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

        entry = self.make_voucher(self.other_account, debit="600.000")
        JournalLine.objects.filter(entry=entry).update(
            subsidiary_entity_type=SubsidiaryEntityType.WAREHOUSE)
        self.receive_stock("6.000", "100.000", journal_entry=entry)

        result = self.decomposition.decompose(self.company.pk)
        bucket = self.bucket(result, VarianceBucket.OUT_OF_REGISTRY_ACCOUNT)

        self.assertEqual(bucket['amount'], Decimal('600.000'))
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)

    def test_period_cutoff_is_attributed(self):
        """Movement inside the period, voucher dated after it."""
        entry = self.make_voucher(
            self.inventory_account, debit="400.000", date=TODAY + timedelta(days=5))
        self.receive_stock("4.000", "100.000", journal_entry=entry, date=TODAY)

        result = self.decomposition.decompose(self.company.pk, as_of=TODAY)
        bucket = self.bucket(result, VarianceBucket.PERIOD_CUTOFF)

        self.assertEqual(bucket['amount'], Decimal('400.000'))
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)

    def test_ledger_vs_balance_drift_is_diagnostic_not_netted(self):
        """
        Leg A drift must NOT reduce the GL residual — they measure different things,
        and netting one against the other would understate the real problem.
        """
        entry = self.make_voucher(self.inventory_account, debit="1000.000")
        self.receive_stock("10.000", "100.000", journal_entry=entry)
        # Corrupt the cache the way the apply_out clamp does.
        WarehouseStockBalance.objects.filter(
            item=self.item, warehouse=self.warehouse).update(total_value=Decimal('900.000'))

        result = self.decomposition.decompose(self.company.pk)
        drift_bucket = self.bucket(result, VarianceBucket.LEDGER_VS_BALANCE)

        self.assertTrue(drift_bucket['is_diagnostic'])
        self.assertEqual(drift_bucket['amount'], Decimal('100.000'))
        self.assertEqual(result['figures']['subledger_drift'], Decimal('100.000'))
        # Ledger still ties to the GL, so the GL residual stays clean...
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        # ...but the position is NOT reconciled, because the cache lies.
        self.assertFalse(result['figures']['is_reconciled'])
        self.assert_invariant(result)

    def test_zero_quantity_residual_is_reported(self):
        WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.warehouse,
            stock_status=StockStatus.AVAILABLE,
            quantity=_ZERO, total_value=Decimal('12.500'), average_unit_cost=_ZERO,
        )
        result = self.decomposition.decompose(self.company.pk)
        bucket = self.bucket(result, VarianceBucket.ZERO_QTY_RESIDUAL)

        self.assertEqual(bucket['amount'], Decimal('12.500'))
        self.assertTrue(bucket['is_diagnostic'])

    def test_value_only_write_down_counts_as_a_decrease(self):
        """
        A VALUE_ADJUSTMENT_OUT row carries no quantity at all, so the signed-value rule
        cannot read direction from quantity_out. It must still reduce the subledger.
        """
        entry = self.make_voucher(self.inventory_account, debit="1000.000")
        self.receive_stock("10.000", "100.000", journal_entry=entry)
        InventoryStockLedger.objects.create(
            company=self.company, movement_type=StockMovementType.VALUE_ADJUSTMENT_OUT,
            stock_status=StockStatus.AVAILABLE, item=self.item, warehouse=self.warehouse,
            date=TODAY, quantity_in=_ZERO, quantity_out=_ZERO,
            unit_cost=_ZERO, total_cost=Decimal('150.000'),
            running_quantity=Decimal('10.000'), running_value=Decimal('850.000'),
        )
        self.assertEqual(
            self.valuation.ledger_value(self.company.pk), Decimal('850.000'))

    def test_buckets_do_not_double_count(self):
        """Several causes at once — the invariant is what proves they stay exclusive."""
        posted = self.make_voucher(self.inventory_account, debit="1000.000")
        self.receive_stock("10.000", "100.000", journal_entry=posted)

        unposted = self.make_voucher(
            self.inventory_account, debit="500.000", status='DRAFT')
        self.receive_stock("5.000", "100.000", journal_entry=unposted)

        self.receive_stock("2.000", "100.000")                      # no voucher
        self.make_voucher(self.inventory_account, debit="300.000")  # manual JV

        result = self.decomposition.decompose(self.company.pk)
        self.assertEqual(
            self.bucket(result, VarianceBucket.UNPOSTED_VOUCHER)['amount'],
            Decimal('500.000'))
        self.assertEqual(
            self.bucket(result, VarianceBucket.STOCK_WITHOUT_VOUCHER)['amount'],
            Decimal('200.000'))
        self.assertEqual(
            self.bucket(result, VarianceBucket.VOUCHER_WITHOUT_STOCK)['amount'],
            Decimal('-300.000'))
        self.assertEqual(result['figures']['residual_variance'], _ZERO)
        self.assert_invariant(result)


class TestAsOfDate(ReconciliationBase):

    def test_historical_cutoff_ignores_later_movements(self):
        entry = self.make_voucher(
            self.inventory_account, debit="1000.000", date=TODAY - timedelta(days=5))
        self.receive_stock("10.000", "100.000", journal_entry=entry,
                           date=TODAY - timedelta(days=5))
        later = self.make_voucher(self.inventory_account, debit="5000.000", date=TODAY)
        self.receive_stock("50.000", "100.000", journal_entry=later, date=TODAY)

        as_of = TODAY - timedelta(days=1)
        figures = self.valuation.three_way(self.company.pk, as_of=as_of)

        self.assertEqual(figures['ledger_value'], Decimal('1000.000'))
        self.assertEqual(figures['gl_value'], Decimal('1000.000'))
        # A historical cut-off cannot use the live cache, and says so rather than
        # reporting today's balance as if it were the balance back then.
        self.assertIsNone(figures['balance_value'])
        self.assertFalse(figures['is_current'])


class TestReconciliationLifecycle(ReconciliationBase):

    def _clean_reconciliation(self):
        entry = self.make_voucher(self.inventory_account, debit="1000.000")
        self.receive_stock("10.000", "100.000", journal_entry=entry)
        return self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)

    def test_create_runs_and_freezes_figures(self):
        recon = self._clean_reconciliation()
        self.assertEqual(recon.status, ReconciliationStatus.IN_PROGRESS)
        self.assertEqual(recon.ledger_value, Decimal('1000.000'))
        self.assertEqual(recon.gl_value, Decimal('1000.000'))
        self.assertTrue(recon.is_reconciled)
        self.assertIsNotNone(recon.last_run_at)

    def test_closed_figures_survive_later_movements(self):
        """The signed-off numbers are an audit artifact — later stock must not move them."""
        recon = self._clean_reconciliation()
        self.service.submit(recon, self.employee)
        self.service.approve(recon, self.employee)

        later = self.make_voucher(self.inventory_account, debit="9999.000")
        self.receive_stock("99.990", "100.000", journal_entry=later)

        recon.refresh_from_db()
        self.assertEqual(recon.ledger_value, Decimal('1000.000'))
        self.assertEqual(recon.status, ReconciliationStatus.CLOSED)

    def test_second_reconciliation_for_the_same_period_is_refused(self):
        self._clean_reconciliation()
        with self.assertRaises(ValidationError):
            self.service.create_for_period(self.company, self.period, self.employee)

    def test_material_residual_blocks_signoff_without_an_override(self):
        self.receive_stock("5.000", "200.000")  # voucherless stock → real variance
        recon = self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)
        # Force a residual the decomposition cannot explain.
        recon.residual_variance = Decimal('250.000')
        recon.save()

        with self.assertRaises(ValidationError):
            self.service.submit(recon, self.employee)

        recon.override_reason = 'Accepted — clearing next period.'
        recon.save()
        self.service.submit(recon, self.employee)
        self.assertEqual(recon.status, ReconciliationStatus.PENDING_APPROVAL)

    def test_subledger_drift_alone_blocks_signoff(self):
        """A clean GL residual over a lying cache is not a reconciled position."""
        recon = self._clean_reconciliation()
        recon.subledger_drift = Decimal('75.000')
        recon.save()
        with self.assertRaises(ValidationError):
            self.service.submit(recon, self.employee)

    def test_closed_reconciliation_cannot_be_rerun_until_reopened(self):
        recon = self._clean_reconciliation()
        self.service.submit(recon, self.employee)
        self.service.approve(recon, self.employee)

        with self.assertRaises(ValidationError):
            self.service.run(recon, self.employee)

        self.service.reopen(recon, self.employee, 'Late voucher posted.')
        self.service.run(recon, self.employee)
        self.assertEqual(recon.status, ReconciliationStatus.REOPENED)

    def test_reopen_requires_a_reason(self):
        recon = self._clean_reconciliation()
        self.service.submit(recon, self.employee)
        self.service.approve(recon, self.employee)
        with self.assertRaises(ValidationError):
            self.service.reopen(recon, self.employee, '')


class TestRemediationRouting(ReconciliationBase):

    def test_stock_side_variance_raises_a_draft_stock_adjustment(self):
        from inventory_management.stock_adjustment.models import (
            StockAdjustment, StockAdjustmentStatus,
        )
        self.receive_stock("5.000", "200.000")  # voucherless → STOCK_WITHOUT_VOUCHER
        recon = self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)
        line = recon.lines.filter(
            bucket=VarianceBucket.STOCK_WITHOUT_VOUCHER,
            warehouse__isnull=False).first()
        self.assertIsNotNone(line)

        result = self.service.route_line(recon, line, self.employee)
        self.assertEqual(result['document_type'], RoutedDocumentType.STOCK_ADJUSTMENT)

        adjustment = StockAdjustment.objects.get(pk=result['document_id'])
        self.assertEqual(adjustment.status, StockAdjustmentStatus.DRAFT)
        self.assertIn(recon.reconciliation_no, adjustment.reason)
        # The adjustment is empty on purpose — the correcting quantities are a stock
        # decision someone signs for, not something a reconciliation may infer.
        self.assertEqual(adjustment.line_items.count(), 0)
        self.assertEqual(recon.actions.count(), 1)

    def test_unposted_voucher_routes_to_the_existing_voucher(self):
        """Raising a correcting JV here would double the entry."""
        entry = self.make_voucher(
            self.inventory_account, debit="500.000", status='SUBMITTED')
        self.receive_stock("5.000", "100.000", journal_entry=entry)
        recon = self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)
        line = recon.lines.filter(
            bucket=VarianceBucket.UNPOSTED_VOUCHER, detail__is_summary=False).first()

        result = self.service.route_line(recon, line, self.employee)
        self.assertEqual(result['document_type'], RoutedDocumentType.EXISTING_VOUCHER)
        self.assertEqual(result['document_id'], str(entry.pk))
        self.assertEqual(result['voucher_status'], 'SUBMITTED')

    def test_gl_side_variance_returns_a_prefill_and_creates_no_voucher(self):
        """
        The correcting entry is never auto-created: choosing its contra account is the
        judgement a plug button takes away from the accountant.
        """
        self.make_voucher(self.inventory_account, debit="300.000")
        recon = self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)
        line = recon.lines.filter(
            bucket=VarianceBucket.VOUCHER_WITHOUT_STOCK, detail__is_summary=False).first()
        before = JournalEntry.objects.count()

        result = self.service.route_line(recon, line, self.employee)
        self.assertEqual(result['document_type'], RoutedDocumentType.JOURNAL_ENTRY)
        self.assertIn('prefill', result)
        self.assertEqual(JournalEntry.objects.count(), before)

    def test_routing_is_refused_on_a_closed_reconciliation(self):
        self.receive_stock("5.000", "200.000")
        recon = self.service.create_for_period(
            self.company, self.period, self.employee, as_of=TODAY)
        line = recon.lines.filter(detail__is_summary=False).first()
        recon.override_reason = 'accepted'
        recon.save()
        self.service.submit(recon, self.employee)
        self.service.approve(recon, self.employee)

        with self.assertRaises(ValidationError):
            self.service.route_line(recon, line, self.employee)


class TestControlAccountRegistry(ReconciliationBase):

    def test_seed_discovers_configured_and_repointed_accounts(self):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

        entry = self.make_voucher(self.other_account, debit="100.000")
        JournalLine.objects.filter(entry=entry).update(
            subsidiary_entity_type=SubsidiaryEntityType.WAREHOUSE)

        result = self.registry.seed(self.company, employee=self.employee)
        registered = set(self.registry.account_ids(self.company.pk))

        self.assertIn(self.inventory_account.pk, registered)   # from the category
        self.assertIn(self.other_account.pk, registered)       # from posting history
        self.assertTrue(any(r['code'] == '1301' for r in result['created']))

    def test_seed_does_not_sweep_in_contra_accounts(self):
        """
        Selecting on "the voucher came from an inventory document" would drag in that
        voucher's COGS and AP legs. Only warehouse-tagged legs are inventory.
        """
        from inventory_management.material_issue.models import MaterialIssue

        entry = self.make_voucher(
            self.contra_account, debit="400.000", source_model=MaterialIssue)
        self.assertIsNotNone(entry)

        self.registry.seed(self.company, employee=self.employee)
        self.assertNotIn(
            self.contra_account.pk, self.registry.account_ids(self.company.pk))

    def test_seed_is_idempotent_and_respects_deactivation(self):
        self.registry.seed(self.company, employee=self.employee)
        InventoryControlAccount.objects.filter(
            company=self.company, account=self.inventory_account,
        ).update(is_active=False)

        self.registry.seed(self.company, employee=self.employee)
        row = InventoryControlAccount.objects.get(
            company=self.company, account=self.inventory_account)
        self.assertFalse(row.is_active, 'Re-seeding must not resurrect a deactivated account.')

    def test_dry_run_writes_nothing(self):
        InventoryControlAccount.objects.all().delete()
        before = InventoryControlAccount.objects.count()
        result = self.registry.seed(self.company, dry_run=True)
        self.assertTrue(result['dry_run'])
        self.assertTrue(result['created'])
        self.assertEqual(InventoryControlAccount.objects.count(), before)
