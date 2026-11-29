"""
Warehouse scope: which of a company's warehouses a caller may see.

Built on `BatchBase` (the inventory team's own item/company graph), with a
fixture of seven warehouses that between them exercise every route the rule
has:

    W1  project of A, at L1          visible to an L1 caller
    W2  project of A, at L2          hidden from an L1 caller
    W3  no project, A's cost centre  a central store -- visible to everyone in A
    W4  no project, holds A's stock  also a central store
    W5  no project, no link, no stock  belongs to nobody
    W6  project of B, at L1          another company's, in a granted location
    W7  project of A, NO location    visible only to an unrestricted caller

`W3`/`W4` are the reason the helper exists rather than the stock list pages'
`warehouse__project__project_location__in` filter: that filter drops every
warehouse without a project, which on the live data is the central store.

`SharedEndpointLocationTest` is the one that matters most. Valuation, ageing,
ABC and the warehouse dashboard checked the company and nothing else, so a
user granted one location read the stock of every warehouse in the company.
"""

from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError

from cost_center.models import CostCenter
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance
from inventory_management.stock_management.utils.analytics_utils import InventoryAnalyticsUtils
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.warehouse_management.utils import warehouse_scope
from inventory_management.warehouse_management.utils.dashboard_utils import (
    WarehouseDashboardUtils,
)
from inventory_management.warehouse_management.utils.warehouse_scope import (
    WarehouseScope, locations_unrestricted,
)
from project_management.models import Project, ProjectType
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot
from tests.inventory_management_test.test_batch_tracking import BatchBase

SCOPE_MODULE = 'inventory_management.warehouse_management.utils.warehouse_scope'


class WarehouseScopeBase(BatchBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other = CompanyModelSnapShot.objects.create(
            reference_id='SCOPE-B', company_name='Scope B Co', company_short_name='SCB')
        cls.l1 = LocationModelSnapshot.objects.create(
            reference_id='SCOPE-L1', company_reference_id='BAT1', company_name='Batch Co',
            location_name='Site One', location_code='SL1')
        cls.l2 = LocationModelSnapshot.objects.create(
            reference_id='SCOPE-L2', company_reference_id='BAT1', company_name='Batch Co',
            location_name='Site Two', location_code='SL2')

        type_a = ProjectType.objects.create(company=cls.company, type_name='Scope A sites')
        type_b = ProjectType.objects.create(company=cls.other, type_name='Scope B sites')

        def project(code, project_type, location):
            return Project.objects.create(
                project_code=code, project_type=project_type,
                project_location=location, project_name=code)

        cls.w1 = Warehouse.objects.create(
            code='SCOPE-W1', name='A at L1', project=project('SCOPE-P1', type_a, cls.l1))
        cls.w2 = Warehouse.objects.create(
            code='SCOPE-W2', name='A at L2', project=project('SCOPE-P2', type_a, cls.l2))
        cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name='A central')
        cls.w3 = Warehouse.objects.create(
            code='SCOPE-W3', name='A central store', cost_center=cost_center)
        cls.w4 = Warehouse.objects.create(code='SCOPE-W4', name='Unlinked store with A stock')
        cls.w5 = Warehouse.objects.create(code='SCOPE-W5', name='Orphan store')
        cls.w6 = Warehouse.objects.create(
            code='SCOPE-W6', name='B at L1', project=project('SCOPE-P6', type_b, cls.l1))
        cls.w7 = Warehouse.objects.create(
            code='SCOPE-W7', name='A with no location',
            project=project('SCOPE-P7', type_a, None))

        cls._balance(cls.w4, '5.000', '50.000')

    @classmethod
    def _balance(cls, warehouse, qty='10.000', value='100.000', status=StockStatus.AVAILABLE):
        return WarehouseStockBalance.objects.create(
            company=cls.company, item=cls.item, warehouse=warehouse, stock_status=status,
            quantity=Decimal(qty), total_value=Decimal(value),
            average_unit_cost=Decimal('10.000'))

    def ids(self, scope):
        return set(scope.ids())


class ScopeRuleTest(WarehouseScopeBase):

    def test_a_location_restricted_caller_sees_their_sites_and_the_company_stores(self):
        scope = WarehouseScope([self.company.pk], [self.l1.pk])

        self.assertEqual(self.ids(scope), {self.w1.pk, self.w3.pk, self.w4.pk})

    def test_an_unrestricted_caller_sees_every_warehouse_the_company_owns(self):
        """Including W7, whose project has no location to test at all."""
        scope = WarehouseScope([self.company.pk], None)

        self.assertEqual(
            self.ids(scope), {self.w1.pk, self.w2.pk, self.w3.pk, self.w4.pk, self.w7.pk})

    def test_another_companys_warehouse_in_a_granted_location_stays_hidden(self):
        scope = WarehouseScope([self.company.pk], [self.l1.pk])

        self.assertNotIn(self.w6.pk, self.ids(scope))

    def test_no_granted_location_still_leaves_the_central_stores(self):
        scope = WarehouseScope([self.company.pk], [])

        self.assertEqual(self.ids(scope), {self.w3.pk, self.w4.pk})

    def test_no_company_is_no_warehouse(self):
        self.assertEqual(self.ids(WarehouseScope([], None)), set())

    def test_narrow_drops_stock_held_outside_the_scope(self):
        self._balance(self.w1, value='700.000')
        self._balance(self.w2, value='900.000')
        scope = WarehouseScope([self.company.pk], [self.l1.pk])

        narrowed = scope.narrow(WarehouseStockBalance.objects.filter(company=self.company))

        self.assertEqual({row.warehouse_id for row in narrowed}, {self.w1.pk, self.w4.pk})

    def test_the_lookup_is_one_query_and_then_free(self):
        scope = WarehouseScope([self.company.pk], [self.l1.pk])

        with self.assertNumQueries(1):
            scope.ids()
        with self.assertNumQueries(0):
            scope.ids()
            scope.contains(self.w1.pk)

    def test_contains(self):
        scope = WarehouseScope([self.company.pk], [self.l1.pk])

        self.assertTrue(scope.contains(str(self.w1.pk)))
        self.assertFalse(scope.contains(self.w2.pk))

    def test_the_fingerprint_follows_the_location_grant(self):
        self.assertEqual(WarehouseScope([self.company.pk], None).fingerprint(), 'all')
        one = WarehouseScope([self.company.pk], [self.l1.pk, self.l2.pk]).fingerprint()
        same = WarehouseScope([self.company.pk], [self.l2.pk, self.l1.pk]).fingerprint()
        other = WarehouseScope([self.company.pk], [self.l1.pk]).fingerprint()

        self.assertEqual(one, same)
        self.assertNotEqual(one, other)


class ScopeResolutionTest(WarehouseScopeBase):

    def _context(self, unrestricted, location_id=None, locations=()):
        context = mock.Mock()
        context.scoped_company_ids = (self.company.pk,)
        context.locations_unrestricted = unrestricted
        context.location_id = location_id
        context.scoped_location_ids = tuple(locations)
        return context

    def test_an_unrestricted_context_is_unrestricted(self):
        self.assertTrue(WarehouseScope.for_context(self._context(True)).unrestricted)

    def test_a_chosen_location_narrows_even_an_unrestricted_caller(self):
        scope = WarehouseScope.for_context(
            self._context(True, location_id=self.l2.pk, locations=(self.l2.pk,)))

        self.assertEqual(self.ids(scope), {self.w2.pk, self.w3.pk, self.w4.pk})

    def test_a_restricted_request_reads_the_callers_locations(self):
        request = mock.Mock()
        with mock.patch(f'{SCOPE_MODULE}.locations_unrestricted', return_value=False), \
             mock.patch(f'{SCOPE_MODULE}.UserAccessServiceUtils') as access:
            access.return_value.get_user_location.return_value = (None, [self.l2])
            scope = WarehouseScope.for_request(request, [self.company.pk])

        self.assertEqual(self.ids(scope), {self.w2.pk, self.w3.pk, self.w4.pk})

    def test_a_superuser_is_unrestricted(self):
        user = mock.Mock(is_superuser=True)

        self.assertTrue(locations_unrestricted(user))

    def test_an_hrm_employee_is_restricted(self):
        user = mock.Mock(is_superuser=False)
        with mock.patch.object(warehouse_scope.UserHandler, 'is_HRM_USER', return_value=True):
            self.assertFalse(locations_unrestricted(user))

    def test_an_unresolvable_user_fails_closed(self):
        user = mock.Mock(is_superuser=False)
        with mock.patch.object(warehouse_scope.UserHandler, 'is_HRM_USER',
                               side_effect=RuntimeError('HRM unreachable')):
            self.assertFalse(locations_unrestricted(user))
        self.assertFalse(locations_unrestricted(None))


class SharedEndpointLocationTest(WarehouseScopeBase):
    """
    The existing stock endpoints, for a caller granted company A at L1 only.

    Each module that resolves scope imports its own `UserAccessServiceUtils`,
    so every one of them is pointed at the same grant.
    """

    def setUp(self):
        super().setUp()
        self._balance(self.w1, value='100.000')
        self._balance(self.w2, value='900.000')
        for target in (
            'inventory_management.stock_management.utils.analytics_utils',
            'inventory_management.warehouse_management.utils.dashboard_utils',
            SCOPE_MODULE,
        ):
            patcher = mock.patch(f'{target}.UserAccessServiceUtils')
            access = patcher.start()
            self.addCleanup(patcher.stop)
            access.return_value.get_user_company.return_value = (self.company, [self.company])
            access.return_value.get_user_location.return_value = (self.l1, [self.l1])
        restricted = mock.patch(f'{SCOPE_MODULE}.locations_unrestricted', return_value=False)
        restricted.start()
        self.addCleanup(restricted.stop)

    def request(self, **query):
        request = mock.Mock()
        request.query_params = dict(query)
        return request

    def test_the_warehouse_dropdown_lists_only_visible_warehouses(self):
        utils = InventoryAnalyticsUtils(self.request(company_id=str(self.company.pk), warehouses='true'))

        listed = {row['id'] for row in utils.utils()['warehouses']['results']}

        self.assertEqual(listed, {self.w1.pk, self.w3.pk, self.w4.pk})

    def test_valuation_excludes_stock_in_an_ungranted_location(self):
        utils = InventoryAnalyticsUtils(self.request())

        valuation = utils.valuation({'company_id': str(self.company.pk)})

        # W1 (100) and W4 (50); W2's 900 is at L2.
        self.assertEqual(Decimal(str(valuation['total_value'])), Decimal('150.000'))

    def test_ageing_excludes_it_too(self):
        utils = InventoryAnalyticsUtils(self.request())

        rows = utils.aging({'company_id': str(self.company.pk)})['items']

        self.assertNotIn('A at L2', {row['warehouse_name'] for row in rows})

    def test_gl_reconciliation_stays_company_wide(self):
        """
        The GL has no location dimension; a narrowed subledger would report a
        variance against the whole-company control account that does not exist.
        """
        utils = InventoryAnalyticsUtils(self.request())

        result = utils.gl_reconciliation({'company_id': str(self.company.pk)})

        self.assertEqual(Decimal(str(result['subledger_value'])), Decimal('1050.000'))

    def test_the_company_summary_counts_only_visible_stock(self):
        utils = WarehouseDashboardUtils(self.request(company_id=str(self.company.pk)))

        summary = utils.company_summary({'company_id': str(self.company.pk)})

        self.assertEqual(Decimal(str(summary['kpis']['total_value'])), Decimal('150.000'))
        self.assertEqual(summary['kpis']['warehouse_total'], 3)

    def test_the_warehouse_panel_refuses_a_warehouse_in_an_ungranted_location(self):
        utils = WarehouseDashboardUtils(self.request())

        with self.assertRaises(ValidationError):
            utils.warehouse_summary({
                'company_id': str(self.company.pk), 'warehouse_id': str(self.w2.pk)})

    def test_the_warehouse_panel_still_opens_the_central_store(self):
        utils = WarehouseDashboardUtils(self.request())

        panel = utils.warehouse_summary({
            'company_id': str(self.company.pk), 'warehouse_id': str(self.w4.pk)})

        self.assertIn('kpis', panel)
