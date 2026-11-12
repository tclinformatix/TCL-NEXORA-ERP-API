"""
Phase 6b: supply to own projects (M-12), end to end.

The plant makes 10 m3 of concrete (received at the order's frozen standard S per m3 — here the sales world's
dearer central cement lifts it above the 65.22 of the execution tests), then supplies 4 m3 to the company's own
tower project through an INTERNAL_PROJECT sales order at a 600/m3 transfer price:

    project WIP  Dr 4S / FG inventory Cr 4S    (the plant warehouse's actual cost)
    memo transfer value 2400.00 — never posted; memo margin 2400 − 4S for the plant
"""
from production.production_order.utils import production_order_service as orders
from sales.delivery.models import DeliveryStatus
from sales.delivery.serializers import DeliveryDetailSerializer
from sales.revenue.utils.margin import profit_center_pnl
from sales.sales_order.models import SalesOrderType

from tests.production_management.base import ExecutionTestBase
from tests.production_management.test_execution import ExecutionHelpers
from tests.sales_management.base import TODAY, D, voucher_lines
from tests.sales_management.test_delivery import DeliveryTestBase, balance


class InternalSupplyTests(ExecutionHelpers, ExecutionTestBase, DeliveryTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from cost_center.models import CostCenter
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from project_management.models import Project
        w = cls.w
        ProcurementAccountingConfig.objects.create(company=w.company, default_ap_account=w.ap,
                                                   default_grn_journal=w.purchase_journal)
        cls.project = Project.objects.create(project_code='SLS-PRJ-OWN', project_name='Own Tower')
        cls.project_cc = CostCenter.objects.create(
            company=w.company, cost_center_type=w.cost_center.cost_center_type, cost_center_name='Tower site',
            cost_center_project=cls.project)

    def produce(self):
        w = self.w
        order = self.released_order()
        self.issue(order, '30.6')
        self.log(order, 10, labour_hours='1', machine_hours='1')
        self.log(order, 20, output_quantity='10')
        self.receive(order, [(w.concrete, 10), (w.slurry, 1)], warehouse=w.plant)
        return orders.complete(order, w.employee)

    def test_plant_output_to_own_project_at_cost_with_memo_margin(self):
        w = self.w
        made = self.produce()
        standard = made.std_unit_cost
        self.assertEqual(balance(w, w.concrete, w.plant).average_unit_cost, standard)
        cost = (4 * standard).quantize(D('0.01'))
        order = self.approve(self.order(lines=[{'item': w.concrete, 'quantity': D('4'), 'unit_price': D('600')}],
                                        order_type=SalesOrderType.INTERNAL_PROJECT, project=self.project,
                                        warehouse=w.plant))
        line = order.lines.get()
        from sales.delivery.utils import delivery_service as ds
        delivery = ds.dispatch(ds.create_from_order(order, w.employee, [{'line': line.pk, 'quantity': D('4')}],
                                                    {'vehicle_no': 'DM-1'}), w.employee)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, DeliveryStatus.DISPATCHED)
        self.assertEqual((delivery.cogs_amount, delivery.memo_transfer_value, delivery.memo_margin),
                         (cost, D('2400.00'), D('2400.00') - cost))
        issue = delivery.material_issue
        self.assertEqual((issue.project_id, issue.cost_center), (self.project.pk, self.project_cc))
        entry = issue.journal_entry
        self.assertBalanced(entry)
        lines = voucher_lines(entry)
        self.assertEqual(lines[w.fg_inventory.code], (D('0'), cost))
        self.assertNotIn(w.revenue.code, lines)
        self.assertEqual(balance(w, w.concrete, w.plant).quantity, D('6'))

        data = DeliveryDetailSerializer(delivery).data
        self.assertEqual((D(data['memo_margin']), D(data['lines'][0]['memo_margin'])), (D('2400.00') - cost, D('2400.00') - cost))
        plant = next(r for r in profit_center_pnl(w.company, TODAY, TODAY, include_unposted=True)['rows']
                     if r['cost_center'] == w.plant_cost_center.cost_center_name)
        self.assertEqual(plant['internal_transfers'], D('2400.00'))

    def test_external_delivery_has_no_memo_margin(self):
        order = self.open_order('2')
        delivery = self.deliver(order, '2')
        self.assertIsNone(delivery.memo_margin)
        self.assertIsNone(delivery.lines.get().memo_margin)
