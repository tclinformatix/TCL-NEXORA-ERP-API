"""Phase 3: deliveries (O-04) — stock out, cost of sales, own-project supply, reversal, exposure."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from accounting.models import JournalEntry
from customer_management.utils.credit_service import customer_exposure
from customer_management.utils.customer_overview import customer_overview
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockReservation, WarehouseStockBalance,
)
from sales.delivery.models import Delivery, DeliveryStatus
from sales.delivery.utils import delivery_service as ds
from sales.sales_order.models import SalesOrder, SalesOrderLine, SalesOrderStatus, SalesOrderType
from sales.sales_order.utils import sales_order_service as so

from tests.sales_management.base import D, TODAY, APIMixin, stock_in, voucher_lines
from tests.sales_management.test_orders import OrderTestBase

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def balance(w, item, warehouse=None):
    return WarehouseStockBalance.objects.get(item=item, warehouse=warehouse or w.warehouse, stock_status='AVAILABLE')


class DeliveryTestBase(OrderTestBase):

    def open_order(self, quantity='10', price=None, **data):
        row = {'item': self.w.cement, 'quantity': D(quantity)}
        if price is not None:
            row['unit_price'] = D(price)
        order = self.order(lines=[row], **data)
        return self.approve(order)

    def deliver(self, order, quantity, dispatch=True, **header):
        line = order.lines.get()
        delivery = ds.create_from_order(order, self.w.employee, [{'line': line.pk, 'quantity': D(quantity)}],
                                        {'vehicle_no': 'DM-11-2233', **header})
        if dispatch:
            delivery = ds.dispatch(delivery, self.w.employee)
        return Delivery.objects.get(pk=delivery.pk)


class DeliveryDispatchTests(DeliveryTestBase):

    def test_create_numbers_and_defaults(self):
        order = self.open_order()
        delivery = self.deliver(order, '4', dispatch=False)
        self.assertTrue(delivery.delivery_no.startswith('SLS-DN-'))
        self.assertEqual((delivery.status, delivery.warehouse, delivery.customer), (
            DeliveryStatus.DRAFT, self.w.warehouse, self.customer))
        line = delivery.lines.get()
        self.assertEqual((line.quantity, line.base_quantity), (D('4'), D('4')))
        self.assertEqual(ds.deliverable_lines(order)[0]['left'], D('6'))

    def test_partial_dispatch_moves_stock_posts_cogs_and_reholds_the_rest(self):
        w = self.w
        order = self.open_order()
        self.assertEqual(balance(w, w.cement).reserved_quantity, D('10'))
        delivery = self.deliver(order, '4')

        self.assertEqual(delivery.status, DeliveryStatus.DISPATCHED)
        self.assertEqual(delivery.cogs_amount, D('1600'))
        ledger = InventoryStockLedger.objects.get(delivery=delivery)
        self.assertEqual((ledger.movement_type, ledger.quantity_out, ledger.total_cost),
                         (StockMovementType.SALES_ISSUE, D('4'), D('1600')))
        self.assertEqual(ledger.journal_entry, delivery.journal_entry)
        bal = balance(w, w.cement)
        self.assertEqual((bal.quantity, bal.reserved_quantity), (D('96'), D('6')))

        entry = delivery.journal_entry
        self.assertEqual((entry.status, entry.system_source), ('SUBMITTED', 'SALES_DELIVERY'))
        self.assertBalanced(entry)
        self.assertEqual(voucher_lines(entry), {w.cogs.code: (D('1600'), D('0')),
                                                w.inventory.code: (D('0'), D('1600'))})
        inventory_line = entry.lines.get(account=w.inventory)
        self.assertEqual(inventory_line.subsidiary_entity_type, 'WAREHOUSE')

        order = SalesOrder.objects.get(pk=order.pk)
        line = order.lines.get()
        self.assertEqual((order.status, line.delivered_quantity, line.reserved_quantity),
                         (SalesOrderStatus.PARTIALLY_DELIVERED, D('4'), D('6')))
        self.assertEqual(StockReservation.objects.filter(status='CONSUMED').count(), 1)

    def test_backorder_then_full_delivery_closes_the_order(self):
        order = self.open_order()
        self.deliver(order, '4')
        self.deliver(SalesOrder.objects.get(pk=order.pk), '6')
        order = SalesOrder.objects.get(pk=order.pk)
        self.assertEqual(order.status, SalesOrderStatus.DELIVERED)
        self.assertEqual(order.lines.get().reserved_quantity, D('0'))
        self.assertEqual(balance(self.w, self.w.cement).reserved_quantity, D('0'))

    def test_quantity_guards(self):
        order = self.open_order()
        line = order.lines.get()
        self.deliver(order, '7', dispatch=False)
        with self.assertRaisesMessage(ValidationError, 'only 3.000'):
            ds.create_from_order(order, self.w.employee, [{'line': line.pk, 'quantity': D('4')}])
        for rows, message in (([], 'at least one line'),
                              ([{'line': line.pk, 'quantity': D('0')}], 'above zero'),
                              ([{'line': line.pk, 'quantity': 1}, {'line': line.pk, 'quantity': 1}], 'twice'),
                              ([{'line': '00000000-0000-0000-0000-000000000000', 'quantity': 1}], 'not on this')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                ds.create_from_order(order, self.w.employee, rows)

    def test_order_state_guards(self):
        w = self.w
        draft = self.order()
        with self.assertRaisesMessage(ValidationError, 'only an open order'):
            ds.create_from_order(draft, w.employee, [])
        service = self.approve(self.order(order_type=SalesOrderType.SERVICE, warehouse=None,
                                          lines=[{'item': w.pumping, 'quantity': D('3')}]))
        with self.assertRaisesMessage(ValidationError, 'invoice it instead'):
            ds.create_from_order(service, w.employee, [])
        blanket = self.approve(self.order(order_type=SalesOrderType.BLANKET, valid_until=TODAY))
        with self.assertRaisesMessage(ValidationError, 'call-off'):
            ds.create_from_order(blanket, w.employee, [])
        mixed = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('2')},
                                               {'item': w.pumping, 'quantity': D('1')}]))
        pumping = mixed.lines.get(item=w.pumping)
        with self.assertRaisesMessage(ValidationError, 'not a stock item'):
            ds.create_from_order(mixed, w.employee, [{'line': pumping.pk, 'quantity': 1}])
        self.assertEqual([r['item_name'] for r in ds.deliverable_lines(mixed)], ['Cement'])

    def test_warehouse_rules(self):
        w = self.w
        order = self.open_order()
        line = order.lines.get()
        with self.assertRaisesMessage(ValidationError, 'separate delivery'):
            ds.create_from_order(order, w.employee, [{'line': line.pk, 'quantity': 1}], {'warehouse': w.plant})
        from inventory_management.warehouse_management.models import Warehouse
        foreign = Warehouse.objects.create(code='XX-WH', name='Elsewhere')
        with self.assertRaisesMessage(ValidationError, 'another company'):
            ds.create_from_order(order, w.employee, [{'line': line.pk, 'quantity': 1}], {'warehouse': foreign})
        SalesOrderLine.objects.filter(pk=line.pk).update(warehouse=None)
        SalesOrder.objects.filter(pk=order.pk).update(warehouse=None)
        with self.assertRaisesMessage(ValidationError, 'warehouse the goods leave'):
            ds.create_from_order(SalesOrder.objects.get(pk=order.pk), w.employee,
                                 [{'line': line.pk, 'quantity': 1}])

    def test_dispatch_rechecks_open_quantity_and_status(self):
        order = self.open_order()
        first = self.deliver(order, '6', dispatch=False)
        second = self.deliver(order, '4', dispatch=False)
        ds.update_delivery(second, self.w.employee, {}, [{'line': str(order.lines.get().pk), 'quantity': D('4')}])
        ds.dispatch(first, self.w.employee)
        so.close_order(SalesOrder.objects.get(pk=order.pk), self.w.employee, 'customer stopped')
        with self.assertRaisesMessage(ValidationError, 'only an open order'):
            ds.dispatch(second, self.w.employee)
        with self.assertRaisesMessage(ValidationError, 'already dispatched'):
            ds.dispatch(first, self.w.employee)
        empty = self.deliver(self.open_order('2'), '2', dispatch=False)
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'no lines'):
            ds.dispatch(empty, self.w.employee)

    def test_dispatch_refuses_more_than_on_hand(self):
        order = self.open_order('150')   # only 100 on hand; 100 reserved
        with self.assertRaisesMessage(ValidationError, 'Insufficient'):
            self.deliver(order, '120')
        self.assertEqual(Delivery.objects.get().status, DeliveryStatus.DRAFT)

    def test_credit_block_at_dispatch_needs_override(self):
        order = self.open_order()
        delivery = self.deliver(order, '4', dispatch=False)
        self.customer.credit_hold = True
        self.customer.save(update_fields=['credit_hold'])
        with self.assertRaisesMessage(ValidationError, 'Credit blocked'):
            ds.dispatch(delivery, self.w.employee)
        ds.dispatch(delivery, self.w.employee, can_override_credit=True)
        self.assertEqual(Delivery.objects.get(pk=delivery.pk).status, DeliveryStatus.DISPATCHED)

    def test_batch_and_serial_tracked_items(self):
        from inventory_management.models import Batch
        from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
        w = self.w
        w.cement.is_serial_tracked = True
        w.cement.save(update_fields=['is_serial_tracked'])
        order = self.open_order('2')
        line = order.lines.get()
        with self.assertRaises(ValidationError):
            ds.create_from_order(order, w.employee, [{'line': line.pk, 'quantity': 2, 'serial_numbers': ['A']}])
        w.cement.is_serial_tracked, w.cement.is_batch_tracked = False, True
        w.cement.save(update_fields=['is_serial_tracked', 'is_batch_tracked'])
        batch = Batch.objects.create(company=w.company, item=w.cement, batch_number='B-1')
        StockMovementService().apply_in(company=w.company, item=w.cement, warehouse=w.warehouse,
                                        movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
                                        quantity=D('5'), unit_cost=D('420'), batch=batch)
        delivery = ds.create_from_order(order, w.employee, [{'line': line.pk, 'quantity': 2, 'batch': batch.pk}])
        delivery = ds.dispatch(delivery, w.employee)
        dline = delivery.lines.get()
        self.assertEqual((dline.batch, dline.unit_cost, dline.total_cost), (batch, D('420'), D('840')))


class DeliveryLifecycleTests(DeliveryTestBase):

    def test_mark_delivered_and_proof_of_delivery(self):
        order = self.open_order()
        delivery = self.deliver(order, '4')
        with self.assertRaisesMessage(ValidationError, 'Who received'):
            ds.mark_delivered(delivery, self.w.employee)
        from django.utils import timezone
        with self.assertRaisesMessage(ValidationError, 'before dispatch'):
            ds.mark_delivered(delivery, self.w.employee, delivery.dispatched_at - timezone.timedelta(hours=1), 'X')
        delivery = ds.mark_delivered(delivery, self.w.employee, received_by='Site engineer', notes='ok')
        self.assertEqual((delivery.status, delivery.received_by), (DeliveryStatus.DELIVERED, 'Site engineer'))
        with self.assertRaisesMessage(ValidationError, 'Only a dispatched'):
            ds.mark_delivered(delivery, self.w.employee, received_by='again')

        upload = SimpleUploadedFile('pod.pdf', PDF, content_type='application/pdf')
        [attachment] = ds.add_attachments(delivery, self.w.employee, [upload], 'signed challan')
        self.assertEqual((attachment.original_name, attachment.file_kind), ('pod.pdf', 'pdf'))
        with self.assertRaisesMessage(ValidationError, 'already attached'):
            ds.add_attachments(delivery, self.w.employee, [SimpleUploadedFile('again.pdf', PDF)])
        with self.assertRaisesMessage(ValidationError, 'at least one file'):
            ds.add_attachments(delivery, self.w.employee, [])
        ds.remove_attachment(delivery, attachment.pk)
        self.assertFalse(delivery.attachments.exists())
        with self.assertRaisesMessage(ValidationError, 'not attached'):
            ds.remove_attachment(delivery, attachment.pk)
        with patch('sales.delivery.utils.delivery_service.MAX_POD_FILES', 0), \
                self.assertRaisesMessage(ValidationError, 'at most 0'):
            ds.add_attachments(delivery, self.w.employee, [SimpleUploadedFile('x.pdf', PDF)])

    def test_reverse_returns_stock_voids_voucher_and_reopens_the_order(self):
        w = self.w
        order = self.open_order()
        delivery = self.deliver(order, '4')
        with self.assertRaisesMessage(ValidationError, 'reason'):
            ds.reverse(delivery, w.employee, '')
        delivery = ds.reverse(delivery, w.employee, 'wrong truck')
        self.assertEqual(delivery.status, DeliveryStatus.REVERSED)
        self.assertEqual(JournalEntry.objects.get(pk=delivery.journal_entry_id).status, 'ARCHIVED')
        bal = balance(w, w.cement)
        self.assertEqual((bal.quantity, bal.total_value, bal.reserved_quantity), (D('100'), D('40000'), D('10')))
        reversal = InventoryStockLedger.objects.get(delivery=delivery, is_reversal=True)
        self.assertEqual((reversal.movement_type, reversal.quantity_in), (StockMovementType.SALES_ISSUE_REVERSAL, D('4')))
        order = SalesOrder.objects.get(pk=order.pk)
        self.assertEqual((order.status, order.lines.get().delivered_quantity), (SalesOrderStatus.APPROVED, D('0')))
        with self.assertRaisesMessage(ValidationError, 'Only a dispatched'):
            ds.reverse(delivery, w.employee, 'again')
        with self.assertRaisesMessage(ValidationError, 'cancelled or reversed'):
            ds.add_attachments(delivery, w.employee, [SimpleUploadedFile('p.pdf', PDF)])

    def test_reverse_refused_once_invoiced(self):
        delivery = self.deliver(self.open_order(), '4')
        delivery.lines.update(invoiced_quantity=D('4'))
        with self.assertRaisesMessage(ValidationError, 'Reverse the invoice first'):
            ds.reverse(delivery, self.w.employee, 'late')

    def test_cancel_and_update_only_in_draft(self):
        order = self.open_order()
        delivery = self.deliver(order, '4', dispatch=False)
        delivery = ds.update_delivery(delivery, self.w.employee, {'driver_name': 'Karim', 'ticket_no': 'T-9'})
        self.assertEqual((delivery.driver_name, delivery.ticket_no), ('Karim', 'T-9'))
        delivery = ds.cancel(delivery, self.w.employee, 'not needed')
        self.assertEqual(delivery.status, DeliveryStatus.CANCELLED)
        self.assertEqual(ds.deliverable_lines(order)[0]['left'], D('10'))
        for call in (lambda: ds.cancel(delivery, self.w.employee),
                     lambda: ds.update_delivery(delivery, self.w.employee, {})):
            with self.assertRaises(ValidationError):
                call()

    def test_challan_exposure_and_customer_360(self):
        order = self.open_order()
        before = customer_exposure(self.customer)
        delivery = self.deliver(order, '4')
        printed = ds.challan(delivery)
        self.assertEqual((printed['vehicle_no'], printed['lines'][0]['quantity']), ('DM-11-2233', D('4')))

        exposure = customer_exposure(self.customer)
        providers = {p['key']: p['amount'] for p in exposure['parts']}
        # 10 × 500 + 15% VAT = 5750; 4 delivered → 2300 delivered-not-invoiced, 3450 still open.
        self.assertEqual(providers['delivered_not_invoiced'], D('2300.00'))
        self.assertEqual(providers['open_orders'], D('3450.00'))
        self.assertEqual(exposure['total'], before['total'])
        # Invoiced ahead of delivery is counted by neither (the ledger carries it).
        order.lines.update(invoiced_quantity=D('10'))
        providers = {p['key']: p['amount'] for p in customer_exposure(self.customer)['parts']}
        self.assertEqual((providers['delivered_not_invoiced'], providers['open_orders']), (D('0'), D('0')))
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(sections['deliveries']['rows'][0]['delivery_no'], delivery.delivery_no)


class InternalProjectDeliveryTests(DeliveryTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from cost_center.models import CostCenter
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from project_management.models import Project
        w = cls.w
        ProcurementAccountingConfig.objects.create(company=w.company, default_ap_account=w.ap,
                                                   default_grn_journal=w.purchase_journal)
        cls.project = Project.objects.create(project_code='SLS-PRJ-1', project_name='Own Tower')
        cls.project_cc = CostCenter.objects.create(
            company=w.company, cost_center_type=w.cost_center.cost_center_type, cost_center_name='Tower site',
            cost_center_project=cls.project)

    def test_supply_runs_through_material_issue_with_memo_value(self):
        w = self.w
        order = self.open_order('5', '500', order_type=SalesOrderType.INTERNAL_PROJECT, project=self.project)
        delivery = self.deliver(order, '5')
        issue = delivery.material_issue
        self.assertIsNotNone(issue)
        self.assertEqual((issue.status, issue.project_id, issue.cost_center), (
            'APPROVED', self.project.pk, self.project_cc))
        self.assertEqual(delivery.journal_entry, issue.journal_entry)
        self.assertEqual(delivery.cogs_amount, D('2000'))
        # Memo at the order's (transfer) price; never posted.
        self.assertEqual(delivery.memo_transfer_value, D('2500.00'))
        lines = voucher_lines(issue.journal_entry)
        self.assertNotIn(w.revenue.code, lines)
        self.assertEqual(lines[w.inventory.code], (D('0'), D('2000')))
        self.assertEqual(sum(d for d, _ in lines.values()), D('2000'))
        self.assertFalse(InventoryStockLedger.objects.filter(delivery=delivery).exists())
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).status, SalesOrderStatus.DELIVERED)
        self.assertEqual(balance(w, w.cement).quantity, D('95'))
        # Not credit exposure.
        keys = {p['key']: p['amount'] for p in customer_exposure(self.customer)['parts']}
        self.assertEqual(keys['delivered_not_invoiced'], D('0'))

        delivery = ds.reverse(delivery, w.employee, 'wrong pour')
        issue.refresh_from_db()
        self.assertTrue(issue.is_reversed)
        self.assertEqual(balance(w, w.cement).quantity, D('100'))
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).status, SalesOrderStatus.APPROVED)

    def test_project_without_cost_center_is_refused(self):
        from project_management.models import Project
        bare = Project.objects.create(project_code='SLS-PRJ-2', project_name='Bare')
        order = self.open_order('1', '500', order_type=SalesOrderType.INTERNAL_PROJECT, project=bare)
        with self.assertRaisesMessage(ValidationError, 'has no cost center'):
            self.deliver(order, '1')


class DeliveryAPITests(APIMixin, DeliveryTestBase):
    URL = '/api/sales/deliveries/'

    def test_full_flow_over_http(self):
        order = self.open_order()
        line = order.lines.get()
        r = self.client.get(f'{self.URL}order-lines/', {'sales_order': order.pk})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['data'][0]['left'], '10.000' if isinstance(r.data['data'][0]['left'], str) else D('10'))
        r = self.client.post(f'{self.URL}from-order/', {
            'sales_order': str(order.pk), 'vehicle_no': 'DM-1', 'ship_to': str(self.site.pk),
            'warehouse': str(self.w.warehouse.pk), 'lines': [{'line': str(line.pk), 'quantity': '4'}]},
            format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        self.assertEqual(r.data['data']['ship_to_label'], str(self.site))
        r = self.client.put(f'{self.URL}{pk}/update/', {'ticket_no': 'T-1', 'lines': [
            {'line': str(line.pk), 'quantity': '5'}]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['data']['lines'][0]['quantity'], '5.000')
        r = self.client.post(f'{self.URL}{pk}/dispatch/')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data['data']['status'], r.data['data']['invoice_status']), ('DISPATCHED', 'NOT_INVOICED'))
        self.assertTrue(r.data['data']['voucher_no'])
        r = self.client.post(f'{self.URL}{pk}/attachments/', {'files': [SimpleUploadedFile('pod.pdf', PDF)]},
                             format='multipart')
        self.assertEqual(r.status_code, 200, r.data)
        att = r.data['data']['attachments'][0]['id']
        r = self.client.get(f'{self.URL}{pk}/attachments/{att}/download/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b''.join(r.streaming_content), PDF)
        r = self.client.post(f'{self.URL}{pk}/remove-attachment/', {'attachment': att}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(f'{self.URL}{pk}/mark-delivered/', {
            'received_by': 'Engineer', 'arrived_at': '2099-01-01T10:00:00'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'DELIVERED'))
        for path in ('detail/', 'challan/', 'get-history/'):
            self.assertEqual(self.client.get(f'{self.URL}{pk}/{path}').status_code, 200, path)
        r = self.client.get(f'{self.URL}fetch/', {'search': 'DM-1', 'status': 'DELIVERED'})
        self.assertEqual(len(r.data['results']), 1)
        r = self.client.get(f'{self.URL}fetch/', {'date_from': '2000-01-01', 'date_to': '2000-01-02'})
        self.assertEqual(len(r.data['results']), 0)
        r = self.client.get(f'{self.URL}lookups/', {'company': self.w.company.pk})
        self.assertEqual((r.status_code, r.data['data']['can_override_credit']), (200, True))
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        r = self.client.post(f'{self.URL}{pk}/reverse/', {'reason': 'test'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'REVERSED'))

    def test_errors_and_cancel(self):
        order = self.open_order()
        delivery = self.deliver(order, '2', dispatch=False)
        self.assertEqual(self.client.get(f'{self.URL}00000000-0000-0000-0000-000000000000/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.URL}{delivery.pk}/attachments/{delivery.pk}/download/').status_code,
                         404)
        r = self.client.post(f'{self.URL}from-order/', {'sales_order': str(order.pk), 'lines': []}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f'{self.URL}{delivery.pk}/mark-delivered/', {'received_by': 'x'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.get(f'{self.URL}order-lines/', {'sales_order': 'nope'})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f'{self.URL}{delivery.pk}/cancel/', {'reason': 'x'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'CANCELLED'))
        self.assertEqual(self.client.get(f'{self.URL}{delivery.pk}/challan/').status_code, 200)
        r = self.client.get(f'{self.URL}lookups/', {'company': 999999})
        self.assertEqual(r.status_code, 400)
        with patch('sales.delivery.views.service.challan', side_effect=ValueError('boom')):
            self.assertEqual(self.client.get(f'{self.URL}{delivery.pk}/challan/').status_code, 400)
        with patch('sales.delivery.views.DeliveryViewSet.list_queryset', side_effect=ValueError('boom')):
            self.assertEqual(self.client.get(f'{self.URL}fetch/').status_code, 400)
        with patch('sales.delivery.views.DeliveryViewSet.get_scoped', side_effect=ValueError('boom')):
            self.assertEqual(self.client.get(f'{self.URL}{delivery.pk}/get-history/').status_code, 400)

    def test_permission_gates(self):
        order = self.open_order()
        delivery = self.deliver(order, '2', dispatch=False)
        pk = delivery.pk
        gates = [
            ('get', f'{self.URL}fetch/', 'view'), ('get', f'{self.URL}lookups/', 'view'),
            ('get', f'{self.URL}order-lines/', 'view'), ('get', f'{self.URL}{pk}/detail/', 'view'),
            ('get', f'{self.URL}{pk}/challan/', 'view'), ('post', f'{self.URL}from-order/', 'create'),
            ('put', f'{self.URL}{pk}/update/', 'update'), ('post', f'{self.URL}{pk}/dispatch/', 'dispatch'),
            ('post', f'{self.URL}{pk}/mark-delivered/', 'dispatch'),
            ('post', f'{self.URL}{pk}/attachments/', 'update'),
            ('post', f'{self.URL}{pk}/remove-attachment/', 'update'),
            ('get', f'{self.URL}{pk}/attachments/x/download/', 'view'),
            ('post', f'{self.URL}{pk}/reverse/', 'reverse'), ('post', f'{self.URL}{pk}/cancel/', 'cancel'),
            ('get', f'{self.URL}{pk}/get-history/', 'audit-view'),
            ('get', f'{self.URL}get-model-history/', 'audit-view-model'),
        ]
        self.check_permission.return_value = False
        for method, url, perm in gates:
            with self.subTest(url):
                self.check_permission.reset_mock()
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
                self.assertEqual({(c.kwargs['feature'], c.kwargs['action'])
                                  for c in self.check_permission.call_args_list}, {('deliveries', perm)})
