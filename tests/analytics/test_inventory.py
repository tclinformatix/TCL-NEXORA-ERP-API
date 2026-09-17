"""
Inventory analytics: the company-scope hole that was there, and the difference
between a check that found nothing and a check that could not run.

Built on `tests.inventory_management_test.test_batch_tracking.BatchBase` -- the
inventory team's own object graph, which already carries a company, an item, a
warehouse and batch-tracked balances, so the expiry check can be tested from
both sides.

`CompanyScopeTest` is the one that matters. `WarehouseDashboardUtils` and
`InventoryAnalyticsUtils` took `company_id` off the query string and filtered on
it with no membership check at all, so `warehouse-management:view` or
`stock-analytics:view` on ONE company was the same permission on every company
in the deployment: stock position, valuation, ageing, ABC and the GL
reconciliation all answered for whoever was asked about. Confirmed against the
running deployment before the fix -- a user granted one company received HTTP
200 for the other one's summary -- and these tests are what stop it coming back.

The second theme is `UnavailableTest`. Two of the three checks the plan asks for
cannot run on this deployment at all: every item's `min_stock_level` is zero, so
"below minimum" has no threshold, and no stock is batch-tracked, so nothing has
an expiry date. Both would otherwise render as a confident zero, which reads as
"well stocked, nothing expiring" when the truth is that nobody has said what
either would mean.
"""

import datetime as dt
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from inventory_management.models import Batch, Item
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)
from inventory_management.stock_management.utils.analytics_utils import InventoryAnalyticsUtils
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.warehouse_management.utils.dashboard_utils import (
    WarehouseDashboardUtils,
)
from snapshot.models import CompanyModelSnapShot
from tests.inventory_management_test.test_batch_tracking import BatchBase

from analytics.inventory.service import InventoryService

TODAY = timezone.now().date()


class InventoryServiceTestBase(BatchBase):

    def service(self, **params):
        context = mock.Mock()
        context.scoped_company_ids = params.get('companies', (self.company.id,))
        context.as_of = params.get('as_of', TODAY)
        context.warehouse_id = params.get('warehouse_id')
        # Location scope is `tests.analytics.test_warehouse_scope`'s subject;
        # these tests are about what the checks do with a company, so the
        # caller sees every location unless a test says otherwise.
        locations = params.get('locations')
        context.locations_unrestricted = locations is None
        context.location_id = None
        context.scoped_location_ids = tuple(locations or ())
        return InventoryService(context)

    def attention(self, **params):
        return self.service(**params).attention()['data']

    def groups(self, **params):
        return {g['key']: g for g in self.attention(**params)['groups']}

    def unavailable(self, **params):
        return {u['key']: u for u in self.attention(**params)['unavailable']}

    # ── fixture helpers ──────────────────────────────────────────────────

    def _plain_balance(self, qty='100.000', value='1000.000', reserved='0.000',
                       status=StockStatus.AVAILABLE, warehouse=None, item=None):
        """A balance with no batch -- the shape all 110 live rows have."""
        return WarehouseStockBalance.objects.create(
            company=self.company, item=item or self.item,
            warehouse=warehouse or self.wh, stock_status=status,
            quantity=Decimal(qty), reserved_quantity=Decimal(reserved),
            total_value=Decimal(value), average_unit_cost=Decimal('10.000'),
        )

    def _movement(self, movement_type, when, quantity_in='0.000', quantity_out='0.000',
                  warehouse=None, item=None):
        return InventoryStockLedger.objects.create(
            company=self.company, item=item or self.item,
            warehouse=warehouse or self.wh, date=when, movement_type=movement_type,
            quantity_in=Decimal(quantity_in), quantity_out=Decimal(quantity_out),
        )


class CompanyScopeTest(InventoryServiceTestBase):
    """
    The reused endpoints must refuse a company the caller was not granted.

    These drive the utils directly rather than the viewset: the viewset's
    `@require_hrm_permission` round-trips to HRM over HMAC, and the hole was
    never in the feature gate -- the caller genuinely held the feature. It was
    that nothing checked WHICH company they held it for.
    """

    def _grant(self, target, granted):
        """
        Point one module's `UserAccessServiceUtils` at a fixed grant.

        Every module that resolves scope imports its own reference, so patching
        one does not patch the next -- and `company_summary` reaches three of
        them. Missing the innermost one does not fail loudly: the real helper
        caches on `request.user.id`, a `Mock` renders that as a memory address,
        and addresses get reused after a collection. So the call falls through
        to a cache entry another test left behind, and the test passes alone and
        fails in a full run.
        """
        patcher = mock.patch(f'{target}.UserAccessServiceUtils')
        access = patcher.start()
        self.addCleanup(patcher.stop)
        access.return_value.get_user_company.return_value = (
            granted[0] if granted else None, granted)
        access.return_value.get_user_location.return_value = (None, [])
        # The warehouse scope resolves the location grant itself. These tests
        # are about the COMPANY check, so the caller is location-unrestricted;
        # `LocationScopeTest` covers the other half.
        unrestricted = mock.patch(
            'inventory_management.warehouse_management.utils.warehouse_scope'
            '.locations_unrestricted', return_value=True)
        unrestricted.start()
        self.addCleanup(unrestricted.stop)
        return access

    def _dashboard_utils(self, granted, query=None):
        # `company_summary` reaches `InventoryUtils` and `InventoryAnalyticsUtils`
        # as well, and `InventoryUtils` reads `company_id` from the REQUEST
        # rather than from the params it was handed -- so the stub request has to
        # carry it, and all three modules have to be pointed at the same grant.
        request = mock.Mock()
        request.query_params = dict(query or {})
        for target in (
            'inventory_management.warehouse_management.utils.dashboard_utils',
            'inventory_management.manage_inventory.utils.inventory_utils',
            'inventory_management.stock_management.utils.analytics_utils',
        ):
            self._grant(target, granted)
        return WarehouseDashboardUtils(request)

    def _analytics_utils(self, granted):
        request = mock.Mock()
        request.query_params = {}
        self._grant('inventory_management.stock_management.utils.analytics_utils', granted)
        return InventoryAnalyticsUtils(request)

    def _other_company(self):
        return CompanyModelSnapShot.objects.create(
            reference_id='OTHER-INV', company_name='Other Inventory Co',
            company_short_name='OIC')

    def test_the_company_summary_refuses_a_company_the_caller_lacks(self):
        other = self._other_company()
        utils = self._dashboard_utils([self.company])

        with self.assertRaises(ValidationError):
            utils.company_summary({'company_id': str(other.id)})

    def test_the_company_summary_still_serves_the_callers_own_company(self):
        """The fix must refuse the other company without breaking the real one."""
        self._plain_balance()
        utils = self._dashboard_utils(
            [self.company], query={'company_id': str(self.company.id)})

        summary = utils.company_summary({'company_id': str(self.company.id)})

        self.assertEqual(Decimal(str(summary['kpis']['total_value'])), Decimal('1000.000'))

    def test_valuation_refuses_a_company_the_caller_lacks(self):
        other = self._other_company()
        utils = self._analytics_utils([self.company])

        with self.assertRaises(ValidationError):
            utils.valuation({'company_id': str(other.id)})

    def test_ageing_and_abc_refuse_it_too(self):
        """
        All four analytics share one `_company_id`, and the check belongs there
        rather than in each -- but only asserting one of them would let the next
        method added quietly skip it.
        """
        other = self._other_company()
        utils = self._analytics_utils([self.company])

        for method in ('aging', 'abc_analysis', 'gl_reconciliation'):
            with self.subTest(method=method):
                with self.assertRaises(ValidationError):
                    getattr(utils, method)({'company_id': str(other.id)})

    def test_the_warehouse_panel_refuses_a_warehouse_from_another_company(self):
        """
        The company check alone was not enough. The movement ledger, the recent
        movements and the bin count were keyed on `warehouse_id` with no company
        filter, so passing your OWN company with somebody else's warehouse read
        that warehouse's ledger.
        """
        foreign = Warehouse.objects.create(code='FOREIGN-WH', name='Foreign WH')
        utils = self._dashboard_utils([self.company])

        with self.assertRaises(ValidationError):
            utils.warehouse_summary({
                'company_id': str(self.company.id), 'warehouse_id': str(foreign.pk)})

    def test_a_warehouse_holding_the_companys_stock_is_accepted(self):
        """
        Attribution includes "it holds this company's stock", which is how a
        central store with no project link belongs to anyone at all. Rejecting
        those would break the warehouse detail page for the only warehouse that
        matters in this deployment.
        """
        self._plain_balance()
        utils = self._dashboard_utils(
            [self.company], query={'company_id': str(self.company.id)})

        panel = utils.warehouse_summary({
            'company_id': str(self.company.id), 'warehouse_id': str(self.wh.pk)})

        self.assertIn('kpis', panel)

    def test_the_service_never_reads_another_companys_stock(self):
        other = self._other_company()
        self._plain_balance(qty='500.000', value='50000.000')

        data = self.attention(companies=(other.id,))

        self.assertEqual(data['groups'], [])

    def test_no_scope_yields_no_figures_rather_than_all_of_them(self):
        self.assertFalse(self.attention(companies=())['has_scope'])


class UnavailableTest(InventoryServiceTestBase):
    """A check that cannot run says so, instead of returning a confident zero."""

    def test_below_minimum_is_unavailable_when_no_item_has_a_minimum(self):
        """
        The live condition: 2,013 of 2,013 items have `min_stock_level = 0`.
        "0 items below minimum" would be read as "nothing needs ordering".
        """
        self._plain_balance()

        entry = self.unavailable()['stock_below_minimum']

        self.assertIn('minimum stock level', entry['reason'])
        self.assertNotIn('stock_below_minimum', self.groups())

    def test_below_minimum_runs_once_a_single_item_has_one(self):
        """One configured item is enough to make the question answerable."""
        self._plain_balance(qty='2.000')
        Item.objects.filter(pk=self.item.pk).update(
            is_stock_item=True,
            min_stock_level=Decimal('10.000'), reorder_qty=Decimal('25.000'))

        group = self.groups()['stock_below_minimum']

        self.assertEqual(group['count'], 1)
        self.assertNotIn('stock_below_minimum', self.unavailable())
        # Suggested order is the larger of the shortfall (8) and the reorder qty.
        self.assertIn('25.000', group['rows'][0]['note'])

    def test_reserved_stock_does_not_count_as_available(self):
        """
        Available-to-promise, not gross on hand. Stock already committed against
        open demand cannot cover a new requirement, and counting it understates
        the shortage. Every `reserved_quantity` in the live data is zero, so
        nothing there would ever catch this.
        """
        self._plain_balance(qty='12.000', reserved='9.000')
        Item.objects.filter(pk=self.item.pk).update(
            is_stock_item=True, min_stock_level=Decimal('10.000'))

        group = self.groups()['stock_below_minimum']

        # 12 on hand looks fine against a minimum of 10; 3 available does not.
        self.assertEqual(group['count'], 1)
        self.assertEqual(group['severity'], 'warning')

    def test_expiry_is_unavailable_when_nothing_is_batch_tracked(self):
        self._plain_balance()

        entry = self.unavailable()['stock_expiring']

        self.assertIn('batch', entry['reason'])

    def test_expiry_runs_once_batch_stock_exists(self):
        self._seed_batch('LOT-SOON', 5)

        group = self.groups()['stock_expiring']

        self.assertEqual(group['count'], 1)
        self.assertNotIn('stock_expiring', self.unavailable())
        self.assertIn('expires in 5 days', group['rows'][0]['note'])

    def test_an_expired_batch_reads_as_expired_not_as_a_negative_countdown(self):
        self._seed_batch('LOT-GONE', -3)

        group = self.groups()['stock_expiring']

        self.assertIn('expired 3 days ago', group['rows'][0]['note'])

    def test_a_batch_expiring_far_out_is_not_an_alert(self):
        self._seed_batch('LOT-LATER', 200)

        self.assertNotIn('stock_expiring', self.groups())
        # And the check RAN, so it must not be reported unavailable either.
        self.assertNotIn('stock_expiring', self.unavailable())

    def test_an_undated_batch_is_a_data_gap_not_a_risk(self):
        batch = Batch.objects.create(
            company=self.company, item=self.item, batch_number='LOT-UNDATED')
        WarehouseStockBalance.objects.create(
            company=self.company, item=self.item, warehouse=self.wh, batch=batch,
            stock_status=StockStatus.AVAILABLE, quantity=Decimal('10.000'),
            total_value=Decimal('100.000'), average_unit_cost=Decimal('10.000'))

        group = self.groups()['stock_batch_undated']

        self.assertEqual(group['count'], 1)


class IdleStockTest(InventoryServiceTestBase):

    def test_stock_never_issued_is_aged_from_its_first_receipt(self):
        """
        Otherwise a delivery that arrived yesterday is branded dead on arrival,
        which is both wrong and the fastest way to get an attention panel
        ignored.
        """
        self._plain_balance()
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=1),
                       quantity_in='100.000')

        self.assertEqual(self.groups(), {})

    def test_stock_not_issued_for_over_180_days_is_dead(self):
        self._plain_balance(value='40000.000')
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=400),
                       quantity_in='100.000')

        group = self.groups()['stock_idle_dead']

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['severity'], 'danger')
        self.assertEqual(Decimal(group['value']), Decimal('40000.00'))

    def test_stock_idle_between_90_and_180_days_is_non_moving(self):
        self._plain_balance()
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=400),
                       quantity_in='100.000')
        self._movement(StockMovementType.MATERIAL_ISSUE_OUT, TODAY - dt.timedelta(days=120),
                       quantity_out='10.000')

        groups = self.groups()

        self.assertIn('stock_idle_non_moving', groups)
        self.assertNotIn('stock_idle_dead', groups)

    def test_a_recent_issue_keeps_stock_off_the_list_entirely(self):
        self._plain_balance()
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=400),
                       quantity_in='100.000')
        self._movement(StockMovementType.MATERIAL_ISSUE_OUT, TODAY - dt.timedelta(days=5),
                       quantity_out='10.000')

        self.assertEqual(self.groups(), {})

    def test_a_value_write_down_is_not_movement(self):
        """
        `VALUE_ADJUSTMENT_OUT` carries value but no quantity, so it is a
        revaluation, not consumption -- and letting it reset the idle clock
        would hide dead stock behind an accounting entry. That exclusion lives
        in the dead-stock report's `CONSUMING_TYPES`, which this imports.
        """
        self._plain_balance()
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=400),
                       quantity_in='100.000')
        self._movement(StockMovementType.VALUE_ADJUSTMENT_OUT, TODAY - dt.timedelta(days=2))

        self.assertIn('stock_idle_dead', self.groups())

    def test_the_bands_match_the_dead_stock_report(self):
        """
        Section 12: a KPI that disagrees with the report behind it means the
        dashboard invented a rule. Same ledger, same classification, two code
        paths.
        """
        from inventory_management.reports.dead_stock.utils import DeadStockReport
        import inventory_management.reports.base.report_context as report_context

        self._plain_balance(value='40000.000')
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=400),
                       quantity_in='100.000')

        request = mock.Mock()
        request.query_params = {}
        with mock.patch.object(report_context, 'UserAccessServiceUtils') as access, \
             mock.patch.object(report_context.SystemManager,
                               '_check_user_company_permission'):
            access.return_value.get_user_company.return_value = (
                self.company, [self.company])
            built = DeadStockReport(request).build({'company_id': str(self.company.pk)})

        bands = next(section for section in built['sections']
                     if section.get('header') == 'Stock by Movement Band')
        dead = next(row for row in bands['rows']
                    if row['classification'].startswith('Dead stock'))
        group = self.groups()['stock_idle_dead']

        self.assertEqual(group['label'], dead['classification'])
        self.assertEqual(group['count'], dead['lines'])
        self.assertEqual(Decimal(group['value']),
                         Decimal(str(dead['value'])).quantize(Decimal('0.01')))


class HeldStockTest(InventoryServiceTestBase):

    def test_quarantined_stock_is_surfaced(self):
        self._plain_balance(status=StockStatus.QUARANTINE, value='7500.000')

        group = self.groups()['stock_held']

        self.assertEqual(group['count'], 1)
        self.assertEqual(Decimal(group['value']), Decimal('7500.00'))

    def test_no_held_stock_reports_nothing_rather_than_unavailable(self):
        """
        The distinction the other checks turn on. Every balance row carries a
        status, so "none held" is a fact about the stock -- unlike a missing
        minimum level, which is a fact about the configuration.
        """
        self._plain_balance()
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=1),
                       quantity_in='100.000')

        data = self.attention()

        self.assertNotIn('stock_held', {g['key'] for g in data['groups']})
        self.assertNotIn('stock_held', {u['key'] for u in data['unavailable']})


class WarehouseFilterTest(InventoryServiceTestBase):

    def test_a_warehouse_filter_narrows_the_list(self):
        other = Warehouse.objects.create(code='SECOND-WH', name='Second WH')
        self._plain_balance(status=StockStatus.QUARANTINE, value='100.000')
        self._plain_balance(status=StockStatus.QUARANTINE, value='900.000', warehouse=other)

        self.assertEqual(self.groups()['stock_held']['count'], 2)
        self.assertEqual(
            self.groups(warehouse_id=str(other.pk))['stock_held']['count'], 1)

    def test_a_warehouse_outside_the_scope_returns_nothing_not_everything(self):
        """
        The warehouse filter is never validated against the caller's grant, and
        does not need to be: it only narrows a queryset already scoped to their
        companies, so an id from elsewhere yields nothing.
        """
        foreign = Warehouse.objects.create(code='ELSEWHERE-WH', name='Elsewhere')
        self._plain_balance(status=StockStatus.QUARANTINE)

        self.assertEqual(self.groups(warehouse_id=str(foreign.pk)), {})
