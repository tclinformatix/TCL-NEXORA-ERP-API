"""Phase 6a: production orders (M-05) — snapshot, approval, release standards and holds, MTO, cancel."""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from inventory_management.stock_management.models import StockReservation
from production.bom.models import BOMStatus
from production.production_order.models import OrderSource, OrderStatus, OutputRole, ProductionOrder
from production.production_order.utils import production_order_service as orders

from tests.production_management.base import ORDER_APPROVER, ORDER_SUBMIT, ExecutionTestBase, make_bom
from tests.sales_management.base import D, TODAY, APIMixin


class OrderLifecycleTests(ExecutionTestBase):

    def test_snapshot_of_bom_and_routing(self):
        w = self.w
        order = self.new_order('20')
        self.assertTrue(order.order_no.startswith('SLS-PRO-'))
        self.assertEqual((order.bom, order.routing, order.warehouse, order.cost_center),
                         (w.concrete_bom, w.routing, w.plant, w.plant_cost_center))
        cement, sand = order.components.order_by('position')
        self.assertEqual((cement.required_quantity, cement.operation_sequence), (D('61.200'), 10))
        self.assertEqual((sand.required_quantity, sand.issue_method), (D('10.000'), 'BACKFLUSH'))
        batching, mixing = order.operations.order_by('sequence')
        self.assertEqual(batching.planned_hours, D('1.500'))  # 0.5 setup + 0.05 × 20
        self.assertEqual(mixing.planned_hours, D('0'))
        main, slurry = order.outputs.order_by('position')
        self.assertEqual((main.role, main.planned_quantity), (OutputRole.MAIN, D('20')))
        self.assertEqual((slurry.role, slurry.planned_quantity), (OutputRole.BY_PRODUCT, D('2.000')))

        # Editing a draft re-takes the snapshot for the new quantity.
        order = orders.save_order(w.company, w.employee, {'quantity': D('10')}, order)
        self.assertEqual(order.components.get(item=w.cement).required_quantity, D('30.600'))

    def test_release_freezes_the_standard_and_holds_components(self):
        w = self.w
        order, warnings = orders.release(self.approved_order(), w.employee)
        self.assertEqual(warnings, [])
        self.assertEqual(order.status, OrderStatus.RELEASED)
        self.assertEqual((order.std_material, order.std_labour, order.std_machine, order.std_overhead),
                         (D('467.20'), D('100.00'), D('50.00'), D('50.00')))
        self.assertEqual((order.std_recovery, order.std_batch_cost, order.std_unit_cost),
                         (D('15.00'), D('652.20'), D('65.22')))
        self.assertEqual(order.components.get(item=w.cement).std_unit_cost, D('12'))
        batching = order.operations.get(sequence=10)
        self.assertEqual(batching.std_total, D('180'))
        self.assertEqual(order.outputs.get(item=w.slurry).std_unit_value, D('15'))
        cement = order.components.get(item=w.cement)
        self.assertEqual(cement.reserved_quantity, D('30.600'))
        self.assertEqual(StockReservation.objects.filter(source_object_id=str(cement.pk), status='ACTIVE').count(), 1)
        self.assertEqual(orders.availability(order)[0]['available_to_promise'], D('69.400'))

    def test_release_holds_only_what_is_available(self):
        order = self.released_order('50')  # needs 153 cement; the plant has 100
        self.assertEqual(order.components.get(item=self.w.cement).reserved_quantity, D('100'))

    def test_validation(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'not marked as producible'):
            orders.save_order(w.company, w.employee, {'item': w.cement, 'quantity': D('1')})
        with self.assertRaisesMessage(ValidationError, 'no approved BOM'):
            orders.save_order(w.company, w.employee, {'item': w.mortar, 'quantity': D('1')})
        with self.assertRaisesMessage(ValidationError, 'greater than zero'):
            self.new_order('0')
        with self.assertRaisesMessage(ValidationError, 'before the planned start'):
            self.new_order(planned_start=TODAY, planned_end=TODAY - timedelta(days=1))
        draft = make_bom(w, w.concrete, [(w.cement, 1)], status=BOMStatus.DRAFT)
        with self.assertRaisesMessage(ValidationError, 'not the version in force'):
            self.new_order(bom=draft)
        with self.assertRaisesMessage(ValidationError, 'is not a BOM of'):
            self.new_order(bom=make_bom(w, w.mortar, [(w.cement, 1)]))

    def test_approval_flow_and_edit_locks(self):
        w = self.w
        order = self.new_order()
        with patch(ORDER_SUBMIT) as signatory:
            orders.submit_order(order, w.employee)
        signatory.assert_called_once()
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            orders.save_order(w.company, w.employee, {'quantity': D('5')}, order)
        with self.assertRaisesMessage(ValidationError, 'Only an approved'):
            orders.release(order, w.employee)
        with patch('production.production_order.utils.production_order_service.rejection_of',
                   return_value=(w.approver, 'Wrong mix')):
            orders.OrderApprovalHandler.post_rejection_logic(order.pk)
        order.refresh_from_db()
        self.assertEqual((order.status, order.rejection_reason), (OrderStatus.REJECTED, 'Wrong mix'))
        self.assertEqual(orders.OrderApprovalHandler.get_main_status(order.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            orders.OrderApprovalHandler.post_rejection_logic(order.pk)
        with patch(ORDER_SUBMIT):
            orders.submit_order(order, w.employee)
        with patch(ORDER_APPROVER, return_value=w.approver):
            orders.OrderApprovalHandler.post_approval_logic(order.pk)
        order.refresh_from_db()
        self.assertEqual((order.status, order.approved_by), (OrderStatus.APPROVED, w.approver))
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            orders.OrderApprovalHandler.post_approval_logic(order.pk)

    def test_cancel_and_complete_rules(self):
        w = self.w
        order = self.released_order()
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            orders.cancel(order, w.employee, ' ')
        with self.assertRaisesMessage(ValidationError, 'Nothing has been received'):
            orders.complete(order, w.employee)
        order = orders.cancel(order, w.employee, 'Plant down')
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertEqual(order.components.get(item=w.cement).reserved_quantity, D('0'))
        self.assertFalse(StockReservation.objects.filter(status='ACTIVE').exists())
        with self.assertRaisesMessage(ValidationError, 'cannot be cancelled'):
            orders.cancel(order, w.employee, 'again')
        with self.assertRaisesMessage(ValidationError, 'Cannot complete'):
            orders.complete(order, w.employee)

    def test_bom_in_force_may_be_a_superseded_version(self):
        w = self.w
        successor = make_bom(w, w.concrete, [(w.cement, 40)], is_default=True, code=w.concrete_bom.code, version=2,
                             previous_version=w.concrete_bom, valid_from=TODAY + timedelta(days=3))
        w.concrete_bom.status = BOMStatus.SUPERSEDED
        w.concrete_bom.save()
        self.assertEqual(self.new_order().bom, w.concrete_bom)
        self.assertEqual(self.new_order(planned_start=TODAY + timedelta(days=3)).bom, successor)


class MakeToOrderTests(ExecutionTestBase):

    def sales_line(self, status='APPROVED', fulfilment='MAKE_TO_ORDER', quantity='12'):
        from customer_management.models import Customer
        from sales.sales_order.models import SalesOrder, SalesOrderLine
        w = self.w
        customer = Customer.objects.create(company=w.company, customer_name='Builder')
        so = SalesOrder.objects.create(company=w.company, customer=customer, document_date=TODAY, status=status)
        return SalesOrderLine.objects.create(sales_order=so, line_no=1, item=w.concrete, uom=w.m3,
                                             quantity=D(quantity), unit_price=D('6000'), fulfilment=fulfilment)

    def test_order_from_a_make_to_order_line(self):
        w = self.w
        line = self.sales_line()
        order = orders.create_from_sales_line(line, w.employee)
        self.assertEqual((order.source, order.sales_order_line, order.quantity),
                         (OrderSource.SALES_ORDER, line, D('12')))
        with self.assertRaisesMessage(ValidationError, 'already covered'):
            orders.create_from_sales_line(line, w.employee)
        orders.cancel(order, w.employee, 'redo')
        with self.assertRaisesMessage(ValidationError, 'At most 12'):
            orders.create_from_sales_line(line, w.employee, {'quantity': D('13')})
        part = orders.create_from_sales_line(line, w.employee, {'quantity': D('5')})
        self.assertEqual(part.quantity, D('5'))
        with self.assertRaisesMessage(ValidationError, 'Fixed by the sales order line'):
            orders.save_order(w.company, w.employee, {'item': w.mortar}, part)

    def test_only_open_make_to_order_lines(self):
        with self.assertRaisesMessage(ValidationError, 'Only a make-to-order'):
            orders.create_from_sales_line(self.sales_line(fulfilment='STOCK'), self.w.employee)
        with self.assertRaisesMessage(ValidationError, 'is not open'):
            orders.create_from_sales_line(self.sales_line(status='DRAFT'), self.w.employee)


class OrderAPITests(APIMixin, ExecutionTestBase):
    URL = '/api/production/production-orders/'

    def test_create_submit_release_through_the_api(self):
        w = self.w
        company = str(w.company.pk)
        lookups = self.client.get(f'{self.URL}lookups/', {'company': company}).json()['data']
        concrete = next(i for i in lookups['items'] if i['id'] == str(w.concrete.pk))
        self.assertEqual(concrete['bom']['code'], w.concrete_bom.code)
        # The form sends blank store / cost center as null: the defaults apply.
        response = self.client.post(f'{self.URL}create/', {'company': company, 'item': str(w.concrete.pk),
                                                          'quantity': '10', 'warehouse': None, 'cost_center': None,
                                                          'planned_end': None}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        pk = response.json()['data']['id']
        self.assertEqual((response.json()['data']['warehouse'], response.json()['data']['cost_center']),
                         (str(w.plant.pk), str(w.plant_cost_center.pk)))
        self.assertEqual(len(response.json()['data']['components']), 2)
        response = self.client.put(f'{self.URL}{pk}/update/', {'quantity': '20'}, format='json')
        self.assertEqual(response.json()['data']['quantity'], '20.000')
        with patch(ORDER_SUBMIT):
            self.assertEqual(self.client.post(f'{self.URL}{pk}/submit-approval/').json()['data']['status'],
                             'PENDING_APPROVAL')
        self.assertContains(self.client.delete(f'{self.URL}{pk}/delete/'), 'Only a draft', status_code=400)
        with patch(ORDER_APPROVER, return_value=w.approver):
            orders.OrderApprovalHandler.post_approval_logic(pk)
        response = self.client.post(f'{self.URL}{pk}/release/', {'date': str(TODAY)}, format='json')
        self.assertEqual(response.json()['data']['status'], 'RELEASED', response.content)
        self.assertEqual(response.json()['warnings'], [])
        self.assertEqual(len(self.client.get(f'{self.URL}{pk}/availability/').json()['data']), 2)
        self.assertEqual(len(self.client.get(f'{self.URL}fetch/', {'company': company, 'status': 'RELEASED,DRAFT',
                                                                   'search': 'concrete'}).json()['results']), 1)
        self.assertContains(self.client.get(f'{self.URL}fetch/', {'status': 'LIVE'}), 'Unknown status', status_code=400)
        self.assertContains(self.client.post(f'{self.URL}{pk}/complete/'), 'Nothing has been received',
                            status_code=400)
        self.assertEqual(self.client.post(f'{self.URL}{pk}/cancel/', {'reason': 'x'}, format='json')
                         .json()['data']['status'], 'CANCELLED')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}{pk}/detail/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}00000000-0000-0000-0000-000000000000/detail/').status_code, 404)

    def test_draft_delete_and_from_sales_line(self):
        w = self.w
        order = self.new_order()
        self.assertEqual(self.client.delete(f'{self.URL}{order.pk}/delete/').status_code, 200)
        self.assertFalse(ProductionOrder.objects.filter(pk=order.pk).exists())
        line = MakeToOrderTests.sales_line(self)
        response = self.client.post(f'{self.URL}from-sales-line/', {'sales_order_line': str(line.pk)}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['data']['sales_order_no'], line.sales_order.order_no)
        self.assertContains(self.client.post(f'{self.URL}from-sales-line/', {'sales_order_line': str(order.pk)},
                                             format='json'), 'not found', status_code=400)


class ImportTests(SimpleTestCase):

    def test_order_and_receipt_handlers_are_registered(self):
        from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT
        self.assertIn('Production Order', NOTIFICATION_APPROVAL_LINK_DICT)
        self.assertIn('Production Receipt', NOTIFICATION_APPROVAL_LINK_DICT)
