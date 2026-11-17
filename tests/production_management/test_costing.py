"""
Phase 6a: order close + variance (M-09), worked by hand on the reference order (standard 65.22/m3).

Adverse case — 10 m3 received with slurry 1 m3:
    actual material: cement 31 × 12 = 372 (standard 30.6 → usage 0.4 × 12 = 4.80) + backflushed sand 5 × 20 = 100
    actual conversion: batching 1.2 h labour / 1.0 h machine = 120 + 50 + 30 = 200, mixing 10 × 2 = 20 → 220
                       (standard 200 → conversion variance 20)
    credited at standard: 10 × 65.22 + 1 × 15 = 667.20
    WIP left = 372 + 100 + 220 − 667.20 = 24.80 = 4.80 usage + 0 price + 20 conversion + 0 yield
"""
from django.core.exceptions import ValidationError

from production.costing.utils import production_cost_service as costing
from production.production_order.models import OrderStatus
from production.production_order.utils import production_order_service as orders

from tests.production_management.base import ExecutionTestBase
from tests.production_management.test_execution import ExecutionHelpers
from tests.sales_management.base import D, APIMixin, stock_in, voucher_lines


class CostingTests(ExecutionHelpers, ExecutionTestBase):

    def run_order(self, cement, receive, labour='1.2'):
        w = self.w
        order = self.released_order()
        self.issue(order, cement, allow_excess=True)
        self.log(order, 10, labour_hours=labour, machine_hours='1.0')
        self.log(order, 20, output_quantity='10')
        self.receive(order, [(w.concrete, receive), (w.slurry, D(str(receive)) / 10)])
        return orders.complete(order, w.employee)

    def test_adverse_variance_on_close_and_reopen(self):
        w = self.w
        order = self.run_order(31, 10)
        cost = costing.order_cost(order)
        self.assertEqual((cost['actual_material'], cost['actual_conversion'], cost['received_value']),
                         (D('472.00'), D('220.00'), D('667.20')))
        self.assertEqual(cost['variance'], {'material_usage': D('4.80'), 'material_price': D('0.00'),
                                            'conversion': D('20.00'), 'yield': D('0.00'), 'total': D('24.80')})
        order, sheet = costing.close(order, w.employee)
        self.assertEqual((order.status, sheet.total_variance), (OrderStatus.CLOSED, D('24.80')))
        lines = voucher_lines(sheet.journal_entry)
        self.assertEqual(lines[w.prod_variance.code], (D('24.80'), D('0')))
        self.assertEqual(lines[w.wip.code], (D('0'), D('24.80')))
        self.assertEqual(len(sheet.breakdown['components']), 2)
        with self.assertRaisesMessage(ValidationError, 'Complete the order'):
            costing.close(order, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            costing.reopen(order, w.employee, '')
        order = costing.reopen(order, w.employee, 'Late hours to log')
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        with self.assertRaisesMessage(ValidationError, 'Only a closed'):
            costing.reopen(order, w.employee, 'again')
        order, sheet = costing.close(order, w.employee)
        self.assertIsNotNone(sheet.journal_entry)

    def test_favourable_variance(self):
        w = self.w
        # 30 cement (standard 30.6 → −7.20), conversion exactly standard 180 + 20.
        order = self.run_order(30, 10, labour='1.0')
        self.assertEqual(costing.order_cost(order)['variance']['total'], D('-7.20'))
        _, sheet = costing.close(order, w.employee)
        lines = voucher_lines(sheet.journal_entry)
        self.assertEqual(lines[w.prod_variance.code], (D('0'), D('7.20')))
        self.assertEqual(lines[w.wip.code], (D('7.20'), D('0')))

    def test_short_completion_prorates_the_standard(self):
        # 8 of 10 received: standard cement 24.48, conversion 160, sand backflushed 4.
        order = self.run_order('30.6', 8, labour='1.0')
        variance = costing.order_cost(order)['variance']
        self.assertEqual(variance, {'material_usage': D('73.44'), 'material_price': D('0.00'),
                                    'conversion': D('40.00'), 'yield': D('0.00'), 'total': D('113.44')})

    def test_standard_keeps_the_exact_average_cost(self):
        # Extra cement at 12.698 gives an average (12.349) that is not whole cents: it is frozen as is (not rounded to
        # cents), so issuing at that average shows no price variance.
        from production.bom.utils.item_cost import current_unit_cost
        w = self.w
        for store in (w.warehouse, w.plant):  # same average in the plant as company-wide
            stock_in(w, w.cement, 100, '12.698', store)
        average, _ = current_unit_cost(w.cement)
        self.assertNotEqual(average.quantize(D('0.01')), average)
        order = self.run_order('30.6', 10, labour='1.0')
        self.assertEqual(order.components.get(item=w.cement).std_unit_cost, average.quantize(D('0.000001')))
        self.assertEqual(costing.order_cost(order)['variance']['material_price'], D('0.00'))

    def test_nothing_left_in_wip_posts_no_voucher(self):
        w = self.w
        order = self.run_order('30.6', 10, labour='1.0')
        self.assertEqual(costing.order_cost(order)['variance']['total'], D('0.00'))
        _, sheet = costing.close(order, w.employee)
        self.assertIsNone(sheet.journal_entry)


class CostingAPITests(APIMixin, ExecutionHelpers, ExecutionTestBase):
    URL = '/api/production/production-costing/'

    def test_cost_close_reopen(self):
        w = self.w
        order = CostingTests.run_order(self, 31, 10)
        rows = self.client.get(f'{self.URL}fetch/', {'company': str(w.company.pk), 'search': 'concrete'}).json()
        self.assertEqual(rows['results'][0]['total_variance'], 24.8)  # live: computed, a number
        self.assertEqual(self.client.get(f'{self.URL}{order.pk}/cost/').json()['data']['wip_balance'], 24.8)
        response = self.client.post(f'{self.URL}{order.pk}/close/')
        self.assertEqual(response.status_code, 200, response.content)
        closed = self.client.get(f'{self.URL}{order.pk}/cost/').json()['data']['closed']
        self.assertEqual(closed['total_variance'], 24.8)
        self.assertEqual(self.client.get(f'{self.URL}fetch/').json()['results'][0]['total_variance'], 24.8)
        self.assertContains(self.client.post(f'{self.URL}{order.pk}/reopen/', {}, format='json'), 'Give a reason',
                            status_code=400)
        self.assertEqual(self.client.post(f'{self.URL}{order.pk}/reopen/', {'reason': 'x'}, format='json')
                         .status_code, 200)
        history = self.client.get(f'{self.URL}{order.pk}/get-history/')
        self.assertEqual(history.status_code, 200)
        self.assertIn('reopen production order', str(history.json()))
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        self.assertContains(self.client.post(f'{self.URL}{order.pk}/reopen/', {'reason': 'x'}, format='json'),
                            'Only a closed', status_code=400)
