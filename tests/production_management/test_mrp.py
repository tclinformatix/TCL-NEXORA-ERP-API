"""
Phase 6b: MRP-lite (M-11), worked by hand.

Stock: cement 200 central + 100 plant, sand 50 central + 50 plant. Concrete BOM (10 m3): cement 30 + 2% scrap
(3.06 per m3), sand 5 (0.5 per m3).
"""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from production.mrp.models import MrpAction, MrpLine, MrpRunStatus
from production.mrp.utils import mrp_service as mrp
from production.production_order.models import OrderSource
from sales.sales_order.models import Fulfilment, SalesOrderType

from tests.production_management.base import ExecutionTestBase, make_bom
from tests.sales_management.base import TODAY, D, APIMixin
from tests.sales_management.test_orders import OrderTestBase


class MrpBase(ExecutionTestBase, OrderTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from cost_center.models import CostCenter
        from project_management.models import Project, ProjectType
        w = cls.w
        ptype = ProjectType.objects.create(company=w.company, type_name='Plant')
        cls.project = Project.objects.create(project_code='SLS-PLT', project_name='Plant Upkeep', project_type=ptype,
                                             short_name='PLT')
        cls.project_cc = CostCenter.objects.create(
            company=w.company, cost_center_type=w.cost_center.cost_center_type, cost_center_name='Plant stores',
            cost_center_project=cls.project)

    def sales_order(self, *rows, **data):
        """``rows``: (item, quantity[, fulfilment[, requested_date]])."""
        lines = []
        for item, quantity, *rest in rows:
            line = {'item': item, 'quantity': D(str(quantity)), 'unit_price': D('100')}
            if rest:
                line['fulfilment'] = rest[0]
            if len(rest) > 1:
                line['requested_date'] = rest[1]
            lines.append(line)
        return self.approve(self.order(lines=lines, **data))

    def lines(self, run):
        return {(l.item.name, l.sales_order_line_id is not None): l for l in run.lines.select_related('item')}

    def plan(self, **params):
        return mrp.run_mrp(self.w.company, self.w.employee, params)


class NettingTests(MrpBase):

    def test_stock_and_make_to_order_demand(self):
        w = self.w
        so = self.sales_order((w.cement, 350), (w.concrete, 20, Fulfilment.MAKE_TO_ORDER))
        self.assertEqual(so.lines.get(item=w.cement).reserved_quantity, D('200'))
        run = self.plan()
        self.assertTrue(run.run_no.startswith('SLS-MRP-'))
        lines = self.lines(run)
        mto = lines[('Concrete M25', True)]
        self.assertEqual((mto.action, mto.suggested_quantity, mto.sales_order_line.sales_order_id),
                         (MrpAction.PRODUCE, D('20'), so.pk))
        cement = lines[('Cement', False)]
        # 150 unreserved on the SO + 61.2 for the MTO concrete; 300 on hand less the 200 reserved.
        self.assertEqual((cement.gross_demand, cement.available, cement.net_shortage, cement.action,
                          cement.low_level_code), (D('211.2'), D('100'), D('111.2'), MrpAction.PURCHASE, 1))
        self.assertEqual({d['source'] for d in cement.demand_detail}, {'SALES_ORDER', 'PLANNED'})
        sand = lines[('Sand', False)]
        self.assertEqual((sand.gross_demand, sand.net_shortage, sand.action), (D('10'), D('0'), MrpAction.NONE))
        self.assertEqual((run.line_count, run.produce_count, run.purchase_count), (3, 1, 1))

    def test_open_orders_are_demand_and_supply(self):
        w = self.w
        self.released_order('10')          # components reserved: no further demand
        self.new_order('10')               # draft: cement 30.6, sand 5 still to find
        self.sales_order((w.concrete, 25))
        lines = self.lines(self.plan())
        concrete = lines[('Concrete M25', False)]
        self.assertEqual((concrete.gross_demand, concrete.scheduled_receipts, concrete.net_shortage, concrete.action),
                         (D('25'), D('20'), D('5'), MrpAction.PRODUCE))
        self.assertEqual(len(concrete.supply_detail), 2)
        cement = lines[('Cement', False)]
        # 30.6 for the draft order + 15.3 planned for the 5 m3 shortfall.
        self.assertEqual(cement.gross_demand, D('45.9'))
        self.assertEqual(cement.action, MrpAction.NONE)

    def test_multi_level_low_level_codes(self):
        from inventory_management.models import Item
        w = self.w
        slab = Item.objects.create(company=w.company, sku='SL01-SLB', sub_category=w.concrete.sub_category,
                                   name='Precast Slab', base_uom=w.uom, purchase_uom=w.uom, sale_uom=w.uom,
                                   is_stock_item=True, is_producible=True)
        make_bom(w, slab, [(w.concrete, 1), (w.cement, 2)], output_quantity='1', name='Slab')
        self.sales_order((slab, 100))
        lines = self.lines(self.plan())
        self.assertEqual((lines[('Precast Slab', False)].low_level_code, lines[('Concrete M25', False)].low_level_code,
                          lines[('Cement', False)].low_level_code), (0, 1, 2))
        self.assertEqual(lines[('Concrete M25', False)].suggested_quantity, D('100'))
        # 200 directly + 306 through the planned concrete; 300 free.
        self.assertEqual((lines[('Cement', False)].gross_demand, lines[('Cement', False)].net_shortage),
                         (D('506'), D('206')))
        self.assertEqual(lines[('Sand', False)].net_shortage, D('0'))

    def test_no_bom_reorder_level_horizon_and_warehouse(self):
        w = self.w
        w.sand.min_stock_level, w.sand.reorder_qty = D('150'), D('40')
        w.sand.save(update_fields=['min_stock_level', 'reorder_qty'])
        self.sales_order((w.mortar, 3))                                         # producible, no BOM
        self.sales_order((w.cement, 500, Fulfilment.STOCK, TODAY + timedelta(days=60)))
        lines = self.lines(self.plan(include_reorder_level=True, horizon_date=TODAY + timedelta(days=30)))
        self.assertEqual((lines[('Mortar', False)].action, lines[('Mortar', False)].bom), (MrpAction.PURCHASE, None))
        sand = lines[('Sand', False)]
        self.assertEqual((sand.net_shortage, sand.suggested_quantity, sand.action), (D('50'), D('80'),
                                                                                   MrpAction.PURCHASE))
        # The far-dated cement line is beyond the horizon; its reservation still holds central stock.
        self.assertNotIn(('Cement', False), lines)
        plant_only = self.lines(self.plan(warehouse=w.plant, include_reorder_level=True))
        self.assertEqual(plant_only[('Sand', False)].available, D('50'))
        with self.assertRaisesMessage(ValidationError, 'horizon cannot be before'):
            self.plan(horizon_date=TODAY - timedelta(days=1))

    def test_blanket_and_service_lines_are_not_demand(self):
        w = self.w
        self.sales_order((w.pumping, 5))
        self.assertEqual(self.plan().line_count, 0)


class ActionTests(MrpBase):

    def requisition_data(self, **extra):
        return {'project': self.project, 'cost_center': self.project_cc, 'to_store': self.w.plant, **extra}

    def test_create_orders_and_requisition(self):
        from production.production_order.models import ProductionOrder
        w = self.w
        so = self.sales_order((w.cement, 350), (w.concrete, 20, Fulfilment.MAKE_TO_ORDER), (w.sand, 120))
        run = self.plan()
        lines = self.lines(run)
        mto = lines[('Concrete M25', True)]
        order = mrp.create_production_order(mto, w.employee)
        self.assertEqual((order.source, order.quantity, order.sales_order_line.sales_order_id),
                         (OrderSource.SALES_ORDER, D('20'), so.pk))
        self.assertIn(run.run_no, order.remarks)
        with self.assertRaisesMessage(ValidationError, 'already been acted on'):
            mrp.create_production_order(mto, w.employee)
        with self.assertRaisesMessage(ValidationError, 'is a purchase line'):
            mrp.create_production_order(lines[('Cement', False)], w.employee)

        purchase = [lines[('Cement', False)].pk, lines[('Sand', False)].pk]
        with self.assertRaisesMessage(ValidationError, 'is a produce line'):
            mrp.create_requisition(run, [mto.pk], w.employee, self.requisition_data())
        with self.assertRaisesMessage(ValidationError, 'Pick at least one'):
            mrp.create_requisition(run, [], w.employee, self.requisition_data())
        with self.assertRaisesMessage(ValidationError, 'Required'):
            mrp.create_requisition(run, purchase, w.employee, {'project': self.project})
        requisition = mrp.create_requisition(run, purchase, w.employee, self.requisition_data(priority='HIGH'))
        self.assertEqual((requisition.requisition_status, requisition.project, requisition.to_store, requisition.priority),
                         ('DRAFT', self.project, w.plant, 'HIGH'))
        rows = {l.requisition_item.name: l for l in requisition.line_items.all()}
        self.assertEqual((rows['Cement'].requisition_quantity, rows['Cement'].requisition_item_type),
                         (D('111.2'), 'GENERAL_ITEMS'))
        self.assertGreater(rows['Cement'].unit_price, 0)                    # average stock cost
        self.assertEqual(set(MrpLine.objects.filter(pk__in=purchase).values_list('requisition', flat=True)),
                         {requisition.pk})

        # The next run counts the draft order and requisition as incoming: nothing new to do.
        again = self.lines(self.plan())
        self.assertNotIn(('Concrete M25', True), again)
        self.assertEqual(again[('Cement', False)].action, MrpAction.NONE)
        self.assertEqual(again[('Cement', False)].supply_detail[0]['source'], 'REQUISITION')
        self.assertTrue(ProductionOrder.objects.filter(pk=order.pk, status='DRAFT').exists())

    def test_store_transfer_requisitions_are_not_supply(self):
        from production.mrp.utils.requisition_from_mrp import build_requisition
        w = self.w
        self.sales_order((w.cement, 350))
        run = self.plan()
        cement = self.lines(run)[('Cement', False)]
        # A requisition issued from the company's own central store only moves stock it already counted.
        build_requisition(run, [cement], w.employee, self.requisition_data(from_store=w.warehouse))
        again = self.lines(self.plan())[('Cement', False)]
        self.assertEqual((again.scheduled_receipts, again.net_shortage), (D('0'), cement.net_shortage))

    def test_replenishment_order_and_archive(self):
        w = self.w
        self.sales_order((w.concrete, 5))
        run = self.plan()
        line = self.lines(run)[('Concrete M25', False)]
        order = mrp.create_production_order(line, w.employee)
        self.assertEqual((order.source, order.quantity, order.bom), (OrderSource.REPLENISHMENT, D('5'),
                                                                    w.concrete_bom))
        cement = self.lines(run)[('Cement', False)]
        mrp.archive(run)
        self.assertEqual(run.status, MrpRunStatus.ARCHIVED)
        with self.assertRaisesMessage(ValidationError, 'already archived'):
            mrp.archive(run)
        with self.assertRaisesMessage(ValidationError, 'is archived'):
            mrp.create_requisition(run, [cement.pk], w.employee, self.requisition_data())

    def test_purchase_unit_and_supplier_price(self):
        from inventory_management.models import ItemSupplier, UnitOfMeasure, UoMConversion
        from supplier_management.models import Supplier
        from production.mrp.utils.requisition_from_mrp import _unit_price, purchase_quantity
        w = self.w
        bag = UnitOfMeasure.objects.create(company=w.company, name='Bag SL01', symbol='bag')
        UoMConversion.objects.create(company=w.company, from_uom=bag, to_uom=w.uom, factor=D('50'))
        w.cement.purchase_uom = bag
        w.cement.save(update_fields=['purchase_uom'])
        self.assertEqual(purchase_quantity(w.cement, D('111.2')), (D('2.224'), bag))
        supplier = Supplier.objects.create(company=w.company, vendor_code='V-1', supplier_name='Cement Co')
        ItemSupplier.objects.create(item=w.cement, supplier=supplier, last_purchase_price=D('480'),
                                    lead_time_days=7, is_preferred=True)
        self.assertEqual(_unit_price(w.cement), D('480'))
        self.sales_order((w.cement, 350))
        cement = self.lines(self.plan())[('Cement', False)]
        self.assertEqual((cement.lead_time_days, cement.order_by), (7, cement.need_by - timedelta(days=7)))


NOWHERE = '00000000-0000-0000-0000-000000000000'
BASE = '/api/production/production-mrp/'
GATES = [
    ('get', 'fetch/', {('production-mrp', 'view')}), ('get', 'lookups/', {('production-mrp', 'view')}),
    ('post', 'run/', {('production-mrp', 'create')}), ('get', '{id}/detail/', {('production-mrp', 'view')}),
    ('post', '{id}/archive/', {('production-mrp', 'update')}),
    ('post', '{id}/create-production-order/', {('production-mrp', 'create')}),
    ('post', '{id}/create-requisition/', {('production-mrp', 'create')}),
    ('get', 'get-model-history/', {('production-mrp', 'audit-view-model')}),
    ('get', '{id}/get-history/', {('production-mrp', 'audit-view')}),
]


class MrpAPITests(APIMixin, MrpBase):

    def test_gates(self):
        self.check_permission.return_value = False
        for method, url, expected in GATES:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                response = getattr(self.client, method)(BASE + url.format(id=NOWHERE), {}, format='json')
                self.assertEqual(response.status_code, 403)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, expected)

    def test_requisition_needs_requisition_permission_too(self):
        def allow(**kwargs):
            return kwargs['feature'] != 'requisition-list'
        self.check_permission.side_effect = allow
        response = self.client.post(BASE + NOWHERE + '/create-requisition/', {}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_flow(self):
        w = self.w
        self.sales_order((w.cement, 350), (w.concrete, 20, Fulfilment.MAKE_TO_ORDER))
        company = str(w.company.pk)
        lookups = self.client.get(BASE + 'lookups/', {'company': company, 'project': self.project.pk}).json()
        lookups = lookups['data']
        self.assertEqual([p['project_code'] for p in lookups['projects']], ['SLS-PLT'])
        self.assertEqual([c['cost_center_name'] for c in lookups['cost_centers']], ['Plant stores'])
        response = self.client.post(BASE + 'run/', {'company': company, 'include_reorder_level': 'true',
                                                   'as_of': TODAY.isoformat()}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        run = response.json()['data']
        url = BASE + run['id'] + '/'
        self.assertEqual(self.client.get(url + 'get-history/').status_code, 200)
        produce = self.client.get(url + 'detail/', {'action': 'PRODUCE'}).json()['data']['lines']
        self.assertEqual([(l['item_name'], l['sales_order']['order_no'] is not None) for l in produce],
                         [('Concrete M25', True)])
        self.assertEqual(self.client.get(url + 'detail/', {'action': 'NOPE'}).status_code, 400)
        self.assertEqual(len(self.client.get(url + 'detail/', {'search': 'cem'}).json()['data']['lines']), 1)
        response = self.client.post(url + 'create-production-order/', {'line': produce[0]['id']}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.client.post(url + 'create-production-order/', {'line': NOWHERE},
                                          format='json').status_code, 400)
        cement = self.client.get(url + 'detail/', {'action': 'PURCHASE'}).json()['data']['lines'][0]
        body = {'lines': [cement['id']], 'project': str(self.project.pk), 'cost_center': str(self.project_cc.pk),
                'to_store': str(w.plant.pk), 'required_by_date': (TODAY + timedelta(days=3)).isoformat()}
        self.assertEqual(self.client.post(url + 'create-requisition/', {**body, 'cost_center': str(w.cost_center.pk)},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(url + 'create-requisition/', {**body, 'project': NOWHERE},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(url + 'create-requisition/', {**body, 'to_store': NOWHERE},
                                          format='json').status_code, 400)
        response = self.client.post(url + 'create-requisition/', body, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        done = self.client.get(url + 'detail/', {'actioned': 'true'}).json()['data']['lines']
        self.assertEqual({l['item_name'] for l in done}, {'Concrete M25', 'Cement'})
        self.assertTrue(all(l['is_actioned'] for l in done))
        self.assertEqual(len(self.client.get(url + 'detail/', {'actioned': 'false'}).json()['data']['lines']), 1)
        self.assertEqual(len(self.client.get(BASE + 'fetch/', {'status': 'COMPLETED', 'search': 'MRP'})
                             .json()['results']), 1)
        self.assertEqual(self.client.get(BASE + 'fetch/', {'status': 'NOPE'}).status_code, 400)
        self.assertEqual(self.client.post(url + 'archive/').status_code, 200)
        self.assertEqual(self.client.post(url + 'archive/').status_code, 400)
        self.assertEqual(self.client.get(BASE + NOWHERE + '/detail/').status_code, 404)
        self.assertEqual(self.client.get(BASE + 'get-model-history/').status_code, 200)
        self.assertEqual(self.client.post(BASE + 'run/', {'company': company, 'warehouse': NOWHERE},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.get(BASE + 'lookups/', {'company': NOWHERE}).status_code, 400)
