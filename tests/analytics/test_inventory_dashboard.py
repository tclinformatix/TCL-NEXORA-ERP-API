"""
The inventory dashboard's endpoints: position, movement, the work queue and the
cached view around them.

Built on `BatchBase` like `test_inventory`, with a stubbed context -- the real
one round-trips to HRM for the caller's grant, and none of these tests are
about that transport. Location scope has its own suite
(`test_warehouse_scope`); here the caller is unrestricted.

Three groups of tests are load-bearing:

  * **Parity.** `signed_value_expression` against `movement_groups.signed_value`
    for every movement type, and the flow's turnover arithmetic against the
    Turnover report's own rows. A KPI that disagrees with the report behind the
    same filters means the dashboard invented a rule.
  * **Honesty.** A shortage check with no minimum levels reports itself
    unavailable rather than a confident zero.
  * **Cost.** Query budgets that do not grow with the number of rows, so the
    page cannot turn into an N+1 the day the ledger is large.
"""

import datetime as dt
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.db.models import Value
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from inventory_management.models import Item
from inventory_management.reports.stock_summary.movement_groups import (
    RECEIPTS, signed_value,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)
from snapshot.models import CompanyModelSnapShot
from tests.inventory_management_test.test_batch_tracking import BatchBase

from analytics.core.context import ERPAnalyticsContext
from analytics.inventory.base import group_value_expression, signed_value_expression
from analytics.inventory.flow import MovementFlow
from analytics.inventory.summary import PositionSummary
from analytics.inventory.views import InventoryAnalyticsViewSet
from analytics.inventory.work import GRANTS, WorkQueue

TODAY = timezone.now().date()


class DashboardTestBase(BatchBase):

    def context(self, **params):
        context = mock.Mock()
        context.scoped_company_ids = params.get('companies', (self.company.id,))
        context.company_id = params.get('company_id', str(self.company.id))
        context.as_of = params.get('as_of', TODAY)
        context.warehouse_id = params.get('warehouse_id')
        context.locations_unrestricted = params.get('unrestricted', True)
        context.location_id = None
        context.scoped_location_ids = tuple(params.get('locations', ()))
        start = params.get('date_from', TODAY - dt.timedelta(days=29))
        end = params.get('date_to', TODAY)
        context.date_from, context.date_to = start, end
        context.resolved_range = lambda today=None: (start, end)
        context.cost_center_id = None
        context.granularity = None
        context.include_unposted = False
        context.refresh = False
        denied = set(params.get('denied', ()))
        context.has = lambda feature, action='view': (feature, action) not in denied
        context.has_any = lambda pairs: any(
            (feature, action) not in denied for feature, action in pairs)
        context.is_superuser = False
        return context

    def _balance(self, qty='100.000', value='1000.000', reserved='0.000',
                 status=StockStatus.AVAILABLE, warehouse=None, item=None):
        return WarehouseStockBalance.objects.create(
            company=self.company, item=item or self.item, warehouse=warehouse or self.wh,
            stock_status=status, quantity=Decimal(qty), reserved_quantity=Decimal(reserved),
            total_value=Decimal(value), average_unit_cost=Decimal('10.000'))

    def _movement(self, movement_type, when, quantity_in='0.000', quantity_out='0.000',
                  cost='0.000', is_reversal=False, item=None):
        return InventoryStockLedger.objects.create(
            company=self.company, item=item or self.item, warehouse=self.wh, date=when,
            movement_type=movement_type, quantity_in=Decimal(quantity_in),
            quantity_out=Decimal(quantity_out), total_cost=Decimal(cost),
            is_reversal=is_reversal)

    def _second_item(self, sku):
        return Item.objects.create(
            company=self.company, sku=sku, sub_category=self.sub, name=f'Item {sku}',
            base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom)


class PositionSummaryTest(DashboardTestBase):

    def summary(self, **params):
        return PositionSummary(self.context(**params)).build()['data']

    def test_value_items_and_held_stock_come_from_one_scan(self):
        self._balance(qty='100.000', value='1000.000')
        self._balance(qty='10.000', value='500.000', status=StockStatus.QUARANTINE)

        position = self.summary()['position']

        self.assertEqual(Decimal(position['value']), Decimal('1500.00'))
        self.assertEqual(Decimal(position['held_value']), Decimal('500.00'))
        self.assertEqual(position['items'], 1)
        self.assertEqual(position['lines'], 2)

    def test_every_status_is_listed_in_the_models_order(self):
        """The chart renders a fixed set; a missing status would shift its colours."""
        self._balance()

        keys = [row['key'] for row in self.summary()['by_status']]

        self.assertEqual(keys, [key for key, _ in StockStatus.choices])

    def test_the_ranking_and_its_remainder_add_up_to_the_stock_on_hand(self):
        self._balance(value='700.000')
        self._balance(value='300.000', item=self._second_item('POS-2'))

        ranking = self.summary()['by_warehouse']
        shown = sum(Decimal(row['value']) for row in ranking['top'])

        self.assertEqual(shown + Decimal(ranking['other']), Decimal(ranking['total']))

    def test_shortage_is_unavailable_when_no_item_has_a_minimum(self):
        self._balance()

        shortage = self.summary()['shortage']

        self.assertFalse(shortage['available'])
        self.assertIn('minimum stock level', shortage['reason'])
        self.assertIsNone(shortage['below'])

    def test_shortage_uses_available_to_promise_and_the_reorder_quantity(self):
        """The reorder report's rule: 12 on hand less 9 reserved is 3 against a 10 minimum."""
        self._balance(qty='12.000', reserved='9.000')
        Item.objects.filter(pk=self.item.pk).update(
            is_stock_item=True, min_stock_level=Decimal('10.000'), reorder_qty=Decimal('25.000'))

        shortage = self.summary()['shortage']

        self.assertEqual((shortage['below'], shortage['out']), (1, 0))
        self.assertEqual(Decimal(shortage['rows'][0]['available']), Decimal('3.000'))
        self.assertEqual(Decimal(shortage['rows'][0]['suggested']), Decimal('25.000'))

    def test_an_item_with_nothing_available_is_out_of_stock(self):
        Item.objects.filter(pk=self.item.pk).update(
            is_stock_item=True, min_stock_level=Decimal('5.000'))

        shortage = self.summary()['shortage']

        self.assertEqual((shortage['below'], shortage['out']), (1, 1))

    def test_another_companys_stock_is_never_counted(self):
        other = CompanyModelSnapShot.objects.create(
            reference_id='POS-OTHER', company_name='Other', company_short_name='OTH')
        self._balance(value='9000.000')

        position = self.summary(companies=(other.id,))['position']

        self.assertEqual(Decimal(position['value']), Decimal('0.00'))

    def test_no_scope_yields_no_figures(self):
        self.assertFalse(self.summary(companies=())['has_scope'])

    def test_the_query_count_does_not_grow_with_the_stock(self):
        for index in range(3):
            self._balance(item=self._second_item(f'POS-Q{index}'))
        with CaptureQueriesContext(connection) as few:
            self.summary()
        for index in range(3, 30):
            self._balance(item=self._second_item(f'POS-Q{index}'))
        with CaptureQueriesContext(connection) as many:
            self.summary()

        self.assertLessEqual(len(few), 10)
        self.assertEqual(len(few), len(many))


class SignedValueParityTest(DashboardTestBase):
    """The SQL twin of `movement_groups.signed_value`, for every movement type."""

    def test_the_expression_matches_the_report_rule_for_every_movement(self):
        shapes = (
            {'quantity_in': '1.000', 'quantity_out': '0.000'},
            {'quantity_in': '0.000', 'quantity_out': '1.000'},
            {'quantity_in': '0.000', 'quantity_out': '0.000'},
        )
        for movement_type, _ in StockMovementType.choices:
            for shape in shapes:
                with self.subTest(movement_type=movement_type, **shape):
                    row = self._movement(movement_type, TODAY, cost='7.000', **shape)
                    expected = signed_value({
                        'quantity_in': Decimal(shape['quantity_in']),
                        'quantity_out': Decimal(shape['quantity_out']),
                        'total_cost': Decimal('7.000'),
                        'movement_type': movement_type,
                    })
                    actual = (InventoryStockLedger.objects.filter(pk=row.pk)
                              .annotate(signed=signed_value_expression())
                              .values_list('signed', flat=True).get())
                    self.assertEqual(Decimal(actual), Decimal(expected))
                    row.delete()

    def test_a_cancelled_receipt_reduces_receipts(self):
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY, quantity_in='10.000', cost='1000.000')
        self._movement(StockMovementType.REVERSAL_RECEIPT, TODAY, quantity_out='2.000', cost='200.000')

        received = (InventoryStockLedger.objects.filter(company=self.company)
                    .aggregate(total=__import__('django.db.models', fromlist=['Sum']).Sum(
                        group_value_expression(RECEIPTS)))['total'])

        self.assertEqual(Decimal(received), Decimal('800.000'))


class MovementFlowTest(DashboardTestBase):

    def flow(self, **params):
        return MovementFlow(self.context(**params)).build()['data']

    def _seed(self, on_hand='120.000'):
        """
        Two receipts and an issue, and the balance they leave behind.

        The balance is not decoration: the fixture warehouse has no project and
        no cost centre, so the company owns it only because it holds the
        company's stock -- exactly as a central store does on the live data.
        Movements with no balance would be in a warehouse the scope rightly
        does not attribute to anyone.
        """
        self._balance(qty=on_hand, value=str(Decimal(on_hand) * 10))
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=60),
                       quantity_in='100.000', cost='1000.000')
        self._movement(StockMovementType.PURCHASE_RECEIPT, TODAY - dt.timedelta(days=10),
                       quantity_in='50.000', cost='500.000')
        self._movement(StockMovementType.MATERIAL_ISSUE_OUT, TODAY - dt.timedelta(days=5),
                       quantity_out='30.000', cost='300.000')

    def test_received_and_consumed_over_the_period(self):
        self._seed()

        totals = self.flow()['totals']

        self.assertEqual(Decimal(totals['received']), Decimal('500.00'))
        self.assertEqual(Decimal(totals['consumed']), Decimal('300.00'))
        self.assertEqual(Decimal(totals['opening_value']), Decimal('1000.00'))
        self.assertEqual(Decimal(totals['closing_value']), Decimal('1200.00'))

    def test_a_reversal_is_not_consumption(self):
        self._seed()
        self._movement(StockMovementType.MATERIAL_ISSUE_OUT, TODAY - dt.timedelta(days=3),
                       quantity_out='5.000', cost='50.000', is_reversal=True)

        self.assertEqual(Decimal(self.flow()['totals']['consumed']), Decimal('300.00'))

    def test_consumption_matches_the_turnover_report(self):
        """Section 12: the same ledger and consumption rule, two code paths."""
        from inventory_management.reports.turnover.utils import TurnoverReport
        import inventory_management.reports.base.report_context as report_context

        self._seed()
        start, end = TODAY - dt.timedelta(days=29), TODAY
        days = (end - start).days + 1

        request = mock.Mock()
        request.query_params = {}
        with mock.patch.object(report_context, 'UserAccessServiceUtils') as access:
            access.return_value.get_user_company.return_value = (self.company, [self.company])
            rows = TurnoverReport(request)._rows(
                InventoryStockLedger.objects.filter(company=self.company), start, end, days)

        consumption = sum((Decimal(str(row['consumption_value'])) for row in rows), Decimal('0'))
        flow = self.flow(date_from=start, date_to=end)

        self.assertEqual(Decimal(flow['totals']['consumed']), consumption.quantize(Decimal('0.01')))

    def test_turnover_is_the_reports_formula_over_signed_ledger_values(self):
        """
        Average inventory from `movement_groups.signed_value` applied row by row
        -- the rule the Turnover and Stock Summary reports state -- then the
        report's own formula for days on hand.

        Deliberately NOT compared against `TurnoverReport._value_at`'s output:
        that method groups by item and movement type without the quantity
        columns `signed_value` reads, so every non-write-down row signs to zero
        and the report's opening and closing values come out as 0. That is a
        defect in the report, recorded here rather than copied into the
        dashboard.
        """
        self._seed()
        start, end = TODAY - dt.timedelta(days=29), TODAY
        days = (end - start).days + 1
        ledger = InventoryStockLedger.objects.filter(company=self.company)

        def value_through(queryset):
            return sum((Decimal(str(signed_value(row))) for row in queryset.values(
                'quantity_in', 'quantity_out', 'total_cost', 'movement_type')), Decimal('0'))

        opening = value_through(ledger.filter(date__lt=start))
        closing = value_through(ledger.filter(date__lte=end))
        average = (opening + closing) / 2
        flow = self.flow(date_from=start, date_to=end)
        consumption = Decimal(flow['totals']['consumed'])

        self.assertEqual(Decimal(flow['totals']['average_inventory']), average.quantize(Decimal('0.01')))
        self.assertEqual(flow['turnover']['days_on_hand'], int(average / consumption * days))

    def test_an_item_consumed_with_nothing_left_has_no_cover(self):
        self._seed(on_hand='0.000')

        cover = self.flow()['cover']

        self.assertEqual(cover['at_risk'], 1)
        self.assertEqual(cover['rows'][0]['cover_days'], 0)

    def test_stock_with_plenty_left_is_not_at_risk(self):
        self._seed(on_hand='500.000')

        self.assertEqual(self.flow()['cover']['at_risk'], 0)

    def test_the_series_adds_up_to_the_period(self):
        self._seed()
        start, end = TODAY - dt.timedelta(days=90), TODAY
        context = self.context(date_from=start, date_to=end)

        series = MovementFlow(context).series()['data']['buckets']
        flow = MovementFlow(context).build()['data']

        self.assertEqual(sum(Decimal(row['consumed']) for row in series),
                         Decimal(flow['totals']['consumed']))
        self.assertEqual(series[-1]['month'], TODAY.replace(day=1).isoformat())

    def test_the_query_count_does_not_grow_with_the_ledger(self):
        self._seed()
        with CaptureQueriesContext(connection) as few:
            self.flow()
        for index in range(25):
            item = self._second_item(f'FLOW-Q{index}')
            self._movement(StockMovementType.MATERIAL_ISSUE_OUT, TODAY - dt.timedelta(days=2),
                           quantity_out='1.000', cost='10.000', item=item)
        with CaptureQueriesContext(connection) as many:
            self.flow()

        self.assertLessEqual(len(few), 8)
        self.assertEqual(len(few), len(many))


class WorkQueueTest(DashboardTestBase):

    def work(self, denied=()):
        return WorkQueue(self.context(denied=denied)).build()['data']

    def test_no_grant_means_no_queries_and_no_groups(self):
        with self.assertNumQueries(0):
            data = self.work(denied=set(GRANTS))

        self.assertEqual(data['groups'], [])

    def test_held_is_the_cache_fingerprint(self):
        context = self.context(denied={pair for pair in GRANTS if pair[0] != 'stock-transfer'})

        self.assertEqual(WorkQueue(context).held(),
                         (('stock-transfer', 'create'), ('stock-transfer', 'submit')))

    def test_a_group_is_only_computed_for_the_grant_that_acts_on_it(self):
        only_counts = {pair for pair in GRANTS if pair != ('physical-count', 'create')}

        with CaptureQueriesContext(connection) as queries:
            data = self.work(denied=only_counts)

        self.assertEqual(data['groups'], [])
        self.assertLessEqual(len(queries), 2)


class CachedViewTest(DashboardTestBase):
    """`InventoryAnalyticsViewSet._serve_provider`, without the HRM round trip
    the decorators make -- exercises the real registered `inventory.summary`
    provider (`PositionSummary`) and its `run()` caching."""

    def serve(self, context):
        request = APIRequestFactory().get('/api/analytics/inventory/summary/')
        view = InventoryAnalyticsViewSet()
        with mock.patch.object(ERPAnalyticsContext, 'build', return_value=context):
            return view._serve_provider(request, 'inventory.summary', 'inventory summary')

    def test_a_second_identical_call_is_answered_from_the_cache(self):
        context = self.context()

        self.assertEqual(self.serve(context).data['cache'], 'miss')
        self.assertEqual(self.serve(context).data['cache'], 'hit')

    def test_another_warehouse_is_another_entry(self):
        self.serve(self.context())

        other = self.serve(self.context(warehouse_id=str(self.wh.pk)))

        self.assertEqual(other.data['cache'], 'miss')

    def test_another_location_grant_is_another_entry(self):
        """Same company, different locations: sharing would leak the other's warehouses."""
        import uuid

        self.serve(self.context(unrestricted=False, locations=(str(uuid.uuid4()),)))

        other = self.serve(self.context(unrestricted=False, locations=(str(uuid.uuid4()),)))

        self.assertEqual(other.data['cache'], 'miss')

    def test_a_failure_is_reported_without_its_detail(self):
        with mock.patch.object(
                PositionSummary, 'build',
                side_effect=RuntimeError('SELECT secret_column FROM hidden_table')):
            response = self.serve(self.context())

        self.assertEqual(response.status_code, 500)
        self.assertNotIn('secret_column', str(response.data))

    def test_every_endpoint_is_routed(self):
        for name in ('summary', 'flow', 'series', 'inbound', 'work', 'attention'):
            with self.subTest(name=name):
                self.assertEqual(reverse(f'analytics:analytics-inventory-{name}'),
                                 f'/api/analytics/inventory/{name}/')


# Kept referenced so linters do not flag the helper import used only in parity.
_ = Value
