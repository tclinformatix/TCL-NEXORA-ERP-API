"""Phase 3: sales invoices (O-05) — every source, VAT, FX, discounts, approval, reversal, Mushak-6.3."""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import Account, Currency, FxRate, JournalEntry
from customer_management.models import PaymentTerm
from customer_management.utils.credit_service import customer_exposure
from customer_management.utils.customer_overview import customer_overview
from inventory_management.stock_management.models import WarehouseStockBalance
from sales.delivery.models import Delivery, DeliveryStatus
from sales.sales_invoice.models import InvoiceSource, InvoiceStatus, SalesInvoice
from sales.sales_invoice.utils import invoice_service as inv
from sales.sales_order.models import SalesOrder, SalesOrderStatus, SalesOrderType
from sales.sales_setup.models import InvoicePolicy

from tests.sales_management.base import D, TODAY, APIMixin, voucher_lines
from tests.sales_management.test_delivery import DeliveryTestBase

SUBMIT = 'sales.sales_invoice.utils.invoice_service.submit_for_signatory'
APPROVER = 'sales.sales_invoice.utils.invoice_service.final_approver'


class InvoiceTestBase(DeliveryTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from accounting.bank_management.models import TreasuryAccountingConfig
        w = cls.w
        cls.fx_gain = Account.objects.create(company=w.company, code='SL014900', name='FX Gain',
                                             account_type='REVENUE', normal_balance='CREDIT',
                                             created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')
        cls.fx_loss = Account.objects.create(company=w.company, code='SL015950', name='FX Loss',
                                             account_type='EXPENSE', normal_balance='DEBIT',
                                             created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')
        TreasuryAccountingConfig.objects.create(company=w.company, default_ar_control=w.ar,
                                                customer_advance_account=w.advance, fx_realized_gain=cls.fx_gain,
                                                fx_realized_loss=cls.fx_loss)

    def submit(self, invoice, can_override_credit=False):
        with patch(SUBMIT):
            return inv.submit_invoice(invoice, self.w.employee, can_override_credit)

    def post(self, invoice, can_override_credit=False):
        invoice = self.submit(invoice, can_override_credit)
        with patch(APPROVER, return_value=self.w.approver):
            inv.SalesInvoiceApprovalHandler.post_approval_logic(invoice.pk)
        return SalesInvoice.objects.get(pk=invoice.pk)

    def delivered(self, quantity='10', deliver='10', **data):
        order = self.open_order(quantity, **data)
        return order, self.deliver(order, deliver)


class DeliveryInvoiceTests(InvoiceTestBase):

    def test_invoice_from_delivery_posts_ar_revenue_vat(self):
        w = self.w
        term = PaymentTerm.objects.create(company=w.company, code='N30', name='Net 30', due_days=30)
        order, delivery = self.delivered(deliver='4', payment_term=term)
        before = customer_exposure(self.customer)['total']
        invoice = inv.create_from_deliveries([delivery], w.employee, {'customer_reference': 'PO-77'})
        self.assertEqual((invoice.source, invoice.sales_order, invoice.status), (
            InvoiceSource.DELIVERY, order, InvoiceStatus.DRAFT))
        self.assertTrue(invoice.invoice_no.startswith('SLS-SI-'))
        self.assertEqual((invoice.net_amount, invoice.tax_amount, invoice.grand_total),
                         (D('2000'), D('300'), D('2300')))
        self.assertEqual(list(invoice.deliveries.all()), [delivery])

        invoice = self.post(invoice)
        self.assertEqual((invoice.status, invoice.approved_by, invoice.due_date),
                         (InvoiceStatus.POSTED, w.approver, TODAY + timedelta(days=30)))
        entry = invoice.journal_entry
        self.assertEqual((entry.system_source, entry.status), ('SALES_INVOICE', 'SUBMITTED'))
        self.assertBalanced(entry)
        self.assertEqual(voucher_lines(entry), {w.ar.code: (D('2300'), D('0')), w.revenue.code: (D('0'), D('2000')),
                                                w.output_vat.code: (D('0'), D('300'))})
        self.assertEqual(entry.lines.get(account=w.ar).subsidiary_entity_type, 'CUSTOMER')

        so_line, d_line = order.lines.get(), delivery.lines.get()
        so_line.refresh_from_db()
        d_line.refresh_from_db()
        self.assertEqual((so_line.invoiced_quantity, d_line.invoiced_quantity), (D('4'), D('4')))
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).invoiced_amount, D('2300'))
        parts = {p['key']: p['amount'] for p in customer_exposure(self.customer)['parts']}
        self.assertEqual(parts['delivered_not_invoiced'], D('0'))
        self.assertEqual(parts['ledger'], D('2300'))
        self.assertEqual(customer_exposure(self.customer)['total'], before)
        self.assertEqual(inv.invoiceable_deliveries(w.company), [])
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(sections['invoices']['rows'][0]['invoice_no'], invoice.invoice_no)

    def test_consolidated_invoice_and_its_rules(self):
        w = self.w
        order = self.open_order()
        first, second = self.deliver(order, '3'), self.deliver(SalesOrder.objects.get(pk=order.pk), '5')
        rows = inv.invoiceable_deliveries(w.company, self.customer)
        self.assertEqual([r['delivery_no'] for r in rows], [first.delivery_no, second.delivery_no])
        invoice = inv.create_from_deliveries([first, second], w.employee)
        self.assertEqual((invoice.source, invoice.lines.count(), invoice.grand_total),
                         (InvoiceSource.CONSOLIDATED, 2, D('4600')))

        other_order = self.open_order('2', ship_to=self.site)
        elsewhere = self.deliver(other_order, '2')
        third = self.deliver(SalesOrder.objects.get(pk=order.pk), '2')
        with self.assertRaisesMessage(ValidationError, 'different sites'):
            inv.create_from_deliveries([third, elsewhere], w.employee)
        with self.assertRaisesMessage(ValidationError, 'at least one delivery'):
            inv.create_from_deliveries([], w.employee)

    def test_pending_invoices_hold_their_quantity(self):
        w = self.w
        order, delivery = self.delivered(deliver='4')
        line = delivery.lines.get()
        inv.create_from_deliveries([delivery], w.employee, selections=[{'delivery_line': line.pk, 'quantity': 3}])
        with self.assertRaisesMessage(ValidationError, 'only 1.000 is left'):
            inv.create_from_deliveries([delivery], w.employee, selections=[{'delivery_line': line.pk,
                                                                            'quantity': 2}])
        rest = inv.create_from_deliveries([delivery], w.employee)
        self.assertEqual(rest.lines.get().quantity, D('1'))
        with self.assertRaisesMessage(ValidationError, 'Nothing is left'):
            inv.create_from_deliveries([delivery], w.employee)
        # A cancelled draft frees its quantity again.
        inv.cancel_invoice(rest, w.employee, 'redo')
        self.assertEqual(inv.delivery_line_left(line), D('1'))

    def test_submit_rechecks_quantities_billed_meanwhile(self):
        w = self.w
        order, delivery = self.delivered(deliver='4')
        first = inv.create_from_deliveries([delivery], w.employee)
        inv.cancel_invoice(first, w.employee)
        second = inv.create_from_deliveries([delivery], w.employee)
        self.post(second)
        SalesInvoice.objects.filter(pk=first.pk).update(status=InvoiceStatus.DRAFT)
        with self.assertRaisesMessage(ValidationError, 'another invoice has billed'):
            self.submit(SalesInvoice.objects.get(pk=first.pk))

    def test_delivery_guards(self):
        w = self.w
        order = self.open_order()
        draft = self.deliver(order, '2', dispatch=False)
        with self.assertRaisesMessage(ValidationError, 'has not been dispatched'):
            inv.create_from_deliveries([draft], w.employee)
        internal_order = self.open_order('1', '500', order_type=SalesOrderType.INTERNAL_PROJECT,
                                         project=self._project())
        Delivery.objects.filter(pk=draft.pk).update(status=DeliveryStatus.DISPATCHED,
                                                    sales_order=internal_order)
        with self.assertRaisesMessage(ValidationError, 'never invoiced'):
            inv.create_from_deliveries([Delivery.objects.get(pk=draft.pk)], w.employee)

    def _project(self):
        from project_management.models import Project
        return Project.objects.create(project_code='SLS-PRJ-INV', project_name='Own')

    def test_order_discounts_are_prorated_and_the_last_bill_takes_the_rest(self):
        w = self.w
        order = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('3')}],
                                        header_discount_amount=D('100')))
        self.assertEqual(order.net_amount, D('1400'))
        d1, invoices = self.deliver(order, '1'), []
        invoices.append(self.post(inv.create_from_deliveries([d1], w.employee)))
        d2 = self.deliver(SalesOrder.objects.get(pk=order.pk), '2')
        invoices.append(self.post(inv.create_from_deliveries([d2], w.employee)))
        self.assertEqual([i.net_amount for i in invoices], [D('466.67'), D('933.33')])
        self.assertEqual(sum(i.net_amount for i in invoices), order.net_amount)
        self.assertEqual(sum(i.grand_total for i in invoices), order.grand_total)

    def test_discount_account_debits_discount_allowed(self):
        w = self.w
        w.sales_config.sales_discount_account = w.discount
        w.sales_config.save(update_fields=['sales_discount_account'])
        order = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('2'), 'discount_percent': D('10')}]))
        invoice = self.post(inv.create_from_deliveries([self.deliver(order, '2')], w.employee))
        self.assertEqual(voucher_lines(invoice.journal_entry), {
            w.ar.code: (D('1035'), D('0')), w.revenue.code: (D('0'), D('1000')),
            w.discount.code: (D('100'), D('0')), w.output_vat.code: (D('0'), D('135'))})


class OrderInvoiceTests(InvoiceTestBase):

    def test_service_lines_and_on_delivery_policy(self):
        w = self.w
        order = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('4')},
                                               {'item': w.pumping, 'quantity': D('5')}]))
        cement, pumping = order.lines.order_by('line_no')
        rows = {r['item_name']: r['left'] for r in inv.invoiceable_order_lines(order)}
        self.assertEqual(rows, {'Cement': D('0'), 'Pumping Service': D('5')})
        with self.assertRaisesMessage(ValidationError, 'billed as they are delivered'):
            inv.create_from_order(order, w.employee, selections=[{'line': cement.pk, 'quantity': 1}])
        invoice = self.post(inv.create_from_order(order, w.employee, selections=[{'line': pumping.pk,
                                                                                  'quantity': 5}]))
        self.assertEqual(voucher_lines(invoice.journal_entry), {
            w.ar.code: (D('1150'), D('0')), w.service_revenue.code: (D('0'), D('1000')),
            w.output_vat.code: (D('0'), D('150'))})
        for rows, message in (([], 'at least one order line'),
                              ([{'line': '00000000-0000-0000-0000-000000000000', 'quantity': 1}], 'not on this'),
                              ([{'line': pumping.pk, 'quantity': 1}], 'only 0.000')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                inv.create_from_order(order, w.employee, selections=rows)

    def test_on_order_policy_bills_goods_ahead_of_delivery(self):
        w = self.w
        w.sales_config.invoice_policy = InvoicePolicy.ON_ORDER
        w.sales_config.save(update_fields=['invoice_policy'])
        order = self.open_order('4')
        invoice = self.post(inv.create_from_order(order, w.employee, selections=[
            {'line': order.lines.get().pk, 'quantity': 4}]))
        self.assertEqual(invoice.grand_total, D('2300'))
        # Delivered later: not billed again, and not counted twice in exposure.
        delivery = self.deliver(SalesOrder.objects.get(pk=order.pk), '4')
        self.assertEqual(inv.delivery_line_left(delivery.lines.get()), D('0'))
        parts = {p['key']: p['amount'] for p in customer_exposure(self.customer)['parts']}
        self.assertEqual((parts['open_orders'], parts['delivered_not_invoiced']), (D('0'), D('0')))

    def test_milestone_percentage(self):
        w = self.w
        w.sales_config.invoice_policy = InvoicePolicy.ON_ORDER
        w.sales_config.save(update_fields=['invoice_policy'])
        order = self.open_order('10')
        invoice = inv.create_from_order(order, w.employee, percent='30')
        self.assertEqual((invoice.source, invoice.milestone_percent, invoice.lines.get().quantity),
                         (InvoiceSource.MILESTONE, D('30'), D('3')))
        for bad in ('0', '120'):
            with self.subTest(bad), self.assertRaisesMessage(ValidationError, 'between 0 and 100'):
                inv.create_from_order(order, w.employee, percent=bad)
        inv.create_from_order(order, w.employee, percent='70')
        with self.assertRaisesMessage(ValidationError, 'Nothing on this order'):
            inv.create_from_order(order, w.employee, percent='10')

    def test_order_guards(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'cannot be invoiced'):
            inv.create_from_order(self.order(), w.employee, percent='10')
        blanket = self.approve(self.order(order_type=SalesOrderType.BLANKET, valid_until=TODAY))
        with self.assertRaisesMessage(ValidationError, 'call-off'):
            inv.create_from_order(blanket, w.employee, percent='10')


class DirectInvoiceTests(InvoiceTestBase):

    def direct(self, lines, **data):
        data.setdefault('customer', self.customer)
        return inv.save_direct(SalesInvoice(company=self.w.company), {**data, 'lines': lines}, self.w.employee)

    def test_service_only_direct_invoice(self):
        w = self.w
        invoice = self.direct([{'item': w.pumping, 'quantity': D('2')}])
        self.assertEqual((invoice.source, invoice.grand_total), (InvoiceSource.DIRECT, D('460')))
        invoice = inv.save_direct(invoice, {'lines': [{'item': w.pumping, 'quantity': D('3')}]}, w.employee)
        self.assertEqual(invoice.grand_total, D('690'))
        invoice = self.post(invoice)
        self.assertIsNone(invoice.sales_order)
        self.assertEqual(voucher_lines(invoice.journal_entry)[w.ar.code], (D('690'), D('0')))

    def test_goods_on_a_direct_invoice_are_delivered_automatically(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'choose the warehouse'):
            self.direct([{'item': w.cement, 'quantity': D('2')}])
        invoice = self.direct([{'item': w.cement, 'quantity': D('2')}, {'item': w.pumping, 'quantity': D('1')}],
                              warehouse=w.warehouse)
        invoice = self.post(invoice)
        order = invoice.sales_order
        self.assertEqual((order.customer_reference, order.status), (invoice.invoice_no, SalesOrderStatus.DELIVERED))
        delivery = invoice.deliveries.get()
        self.assertEqual((delivery.status, delivery.cogs_amount), (DeliveryStatus.DISPATCHED, D('800')))
        line = invoice.lines.get(item=w.cement)
        self.assertEqual((line.sales_order_line.invoiced_quantity, line.delivery_line.invoiced_quantity),
                         (D('2'), D('2')))
        bal = WarehouseStockBalance.objects.get(item=w.cement, warehouse=w.warehouse, stock_status='AVAILABLE')
        self.assertEqual(bal.quantity, D('98'))

        invoice = inv.reverse_invoice(invoice, w.employee, 'returned at the counter')
        self.assertEqual(invoice.status, InvoiceStatus.REVERSED)
        self.assertEqual(Delivery.objects.get(pk=delivery.pk).status, DeliveryStatus.REVERSED)
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).status, SalesOrderStatus.CANCELLED)
        bal.refresh_from_db()
        self.assertEqual(bal.quantity, D('100'))

    def test_direct_invoice_credit_gate_and_exposure(self):
        w = self.w
        invoice = self.direct([{'item': w.pumping, 'quantity': D('500')}])   # 115,000 > 100,000 limit
        with self.assertRaisesMessage(ValidationError, 'Credit blocked'):
            self.submit(invoice)
        invoice = self.submit(invoice, can_override_credit=True)
        parts = {p['key']: p['amount'] for p in customer_exposure(self.customer)['parts']}
        self.assertEqual(parts['unposted_invoices'], D('115000.00'))
        self.assertEqual(inv.unposted_direct_value(self.customer, exclude=invoice), D('0'))

    def test_foreign_currency_rate_and_base_amounts(self):
        w = self.w
        usd = Currency.objects.create(company=w.company, code='USD', name='Dollar', symbol='$', precision=2)
        FxRate.objects.create(company=w.company, from_currency=usd, to_currency=w.currency, rate=D('110'))
        invoice = self.direct([{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('10')}], currency=usd)
        invoice = self.post(invoice)
        self.assertEqual(invoice.exchange_rate, D('110'))
        self.assertEqual(voucher_lines(invoice.journal_entry), {
            w.ar.code: (D('1265'), D('0')), w.service_revenue.code: (D('0'), D('1100')),
            w.output_vat.code: (D('0'), D('165'))})
        eur = Currency.objects.create(company=w.company, code='EUR', name='Euro', symbol='E', precision=2)
        FxRate.objects.create(company=w.company, from_currency=w.currency, to_currency=eur, rate=D('0.008'))
        from sales.common.fx import rate_on
        self.assertEqual(rate_on(w.company, eur, TODAY), D('125'))
        self.assertEqual(rate_on(w.company, w.currency, TODAY), D('1'))
        self.assertEqual(rate_on(w.company, None, TODAY), D('1'))
        gbp = Currency.objects.create(company=w.company, code='GBP', name='Pound', symbol='P', precision=2)
        with self.assertRaisesMessage(ValidationError, 'No GBP'):
            rate_on(w.company, gbp, TODAY)


class InvoiceLifecycleTests(InvoiceTestBase):

    def test_reject_edit_resubmit_and_delete(self):
        w = self.w
        order, delivery = self.delivered(deliver='2')
        invoice = self.submit(inv.create_from_deliveries([delivery], w.employee))
        with patch('sales.sales_invoice.utils.invoice_service.rejection_of', return_value=(w.approver, 'wrong PO')):
            inv.SalesInvoiceApprovalHandler.post_rejection_logic(invoice.pk)
        invoice = SalesInvoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.status, invoice.rejection_reason), (InvoiceStatus.REJECTED, 'wrong PO'))
        self.assertEqual(inv.SalesInvoiceApprovalHandler.get_main_status(invoice.pk), 'rejected')
        invoice = inv.save_direct(invoice, {'customer_reference': 'PO-78'}, w.employee)
        self.assertEqual(invoice.customer_reference, 'PO-78')
        invoice = self.post(invoice)
        for call, message in ((lambda: inv.approve_invoice(invoice), 'not pending'),
                              (lambda: inv.SalesInvoiceApprovalHandler.post_rejection_logic(invoice.pk), 'not pending'),
                              (lambda: self.submit(invoice), 'posted'),
                              (lambda: inv.update_header(invoice, {}, w.employee), 'cannot be changed'),
                              (lambda: inv.save_direct(invoice, {}, w.employee), 'cannot be changed'),
                              (lambda: inv.cancel_invoice(invoice, w.employee), 'reverse a posted one')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                call()

    def test_reverse_rolls_back_and_guards(self):
        w = self.w
        order, delivery = self.delivered(deliver='4')
        invoice = self.post(inv.create_from_deliveries([delivery], w.employee))
        with self.assertRaisesMessage(ValidationError, 'reason'):
            inv.reverse_invoice(invoice, w.employee, ' ')
        SalesInvoice.objects.filter(pk=invoice.pk).update(settled_amount=D('1'))
        with self.assertRaisesMessage(ValidationError, 'Unallocate them first'):
            inv.reverse_invoice(SalesInvoice.objects.get(pk=invoice.pk), w.employee, 'x')
        SalesInvoice.objects.filter(pk=invoice.pk).update(settled_amount=D('0'))
        invoice = inv.reverse_invoice(SalesInvoice.objects.get(pk=invoice.pk), w.employee, 'wrong customer')
        self.assertEqual(JournalEntry.objects.get(pk=invoice.journal_entry_id).status, 'ARCHIVED')
        self.assertEqual(order.lines.get().invoiced_quantity, D('0'))
        self.assertEqual(delivery.lines.get().invoiced_quantity, D('0'))
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).invoiced_amount, D('0'))
        with self.assertRaisesMessage(ValidationError, 'Only a posted'):
            inv.reverse_invoice(invoice, w.employee, 'again')
        empty = inv.create_from_deliveries([delivery], w.employee)
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            self.submit(empty)

    def test_mushak_6_3(self):
        w = self.w
        w.sales_config.vat_registration_no = '000123456-0101'
        w.sales_config.save(update_fields=['vat_registration_no'])
        order, delivery = self.delivered(deliver='2')
        invoice = self.post(inv.create_from_deliveries([delivery], w.employee))
        data = inv.mushak(invoice)
        self.assertEqual((data['form'], data['seller']['bin'], data['vehicle_no']),
                         ('Mushak-6.3', '000123456-0101', 'DM-11-2233'))
        self.assertEqual((data['lines'][0]['vat'], data['totals']['total']), (D('150'), D('1150')))

    def test_payment_status_refresh(self):
        order, delivery = self.delivered(deliver='2')
        invoice = self.post(inv.create_from_deliveries([delivery], self.w.employee))
        self.assertEqual(inv.refresh_payment(invoice, D('100')).payment_status, 'PARTIALLY_PAID')
        self.assertEqual(invoice.open_amount, D('1050'))
        self.assertEqual(inv.refresh_payment(invoice, D('1150')).payment_status, 'PAID')
        self.assertEqual(inv.refresh_payment(invoice, D('0')).payment_status, 'UNPAID')
        SalesInvoice.objects.filter(pk=invoice.pk).update(due_date=TODAY - timedelta(days=3))
        self.assertTrue(SalesInvoice.objects.get(pk=invoice.pk).is_overdue)
        self.assertEqual(SalesInvoice(status=InvoiceStatus.DRAFT).open_amount, D('0'))


class InvoiceAPITests(APIMixin, InvoiceTestBase):
    URL = '/api/sales/invoices/'

    def test_flow_over_http(self):
        w = self.w
        order, delivery = self.delivered(deliver='4')
        r = self.client.get(f'{self.URL}invoiceable-deliveries/', {'company': w.company.pk,
                                                                   'customer': self.customer.pk})
        self.assertEqual((r.status_code, len(r.data['data'])), (200, 1), r.data)
        r = self.client.post(f'{self.URL}from-deliveries/', {'deliveries': [str(delivery.pk)],
                                                             'document_date': str(TODAY), 'notes': 'n'},
                             format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        self.assertEqual(r.data['data']['lines'][0]['delivery_no'], delivery.delivery_no)
        r = self.client.put(f'{self.URL}{pk}/update/', {'customer_reference': 'PO-1'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['customer_reference']), (200, 'PO-1'), r.data)
        with patch(SUBMIT):
            r = self.client.post(f'{self.URL}{pk}/submit-approval/')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'PENDING_APPROVAL'), r.data)
        with patch(APPROVER, return_value=w.approver):
            inv.SalesInvoiceApprovalHandler.post_approval_logic(pk)
        for path in ('detail/', 'mushak/', 'get-history/'):
            self.assertEqual(self.client.get(f'{self.URL}{pk}/{path}').status_code, 200, path)
        r = self.client.get(f'{self.URL}fetch/', {'status': 'POSTED', 'search': 'SI'})
        self.assertEqual(len(r.data['results']), 1)
        r = self.client.get(f'{self.URL}order-lines/', {'sales_order': order.pk})
        self.assertEqual(r.status_code, 200)
        r = self.client.post(f'{self.URL}from-order/', {'sales_order': str(order.pk), 'percent': '10'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.get(f'{self.URL}lookups/', {'company': w.company.pk})
        self.assertEqual((r.status_code, r.data['data']['can_override_credit']), (200, True))
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        r = self.client.post(f'{self.URL}{pk}/reverse/', {'reason': 'x'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'REVERSED'))

    def test_direct_create_delete_cancel_and_errors(self):
        w = self.w
        # Forms send null for an empty Mushak serial (regression: it was rejected).
        r = self.client.post(f'{self.URL}create/', {'company': str(w.company.pk), 'customer': str(self.customer.pk),
                                                   'vat_challan_no': None, 'warehouse': None,
                                                   'lines': [{'item': str(w.pumping.pk), 'quantity': '1'}]},
                             format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['data']['vat_challan_no'], '')
        pk = r.data['data']['id']
        self.assertEqual(self.client.delete(f'{self.URL}{pk}/delete/').status_code, 200)
        r = self.client.post(f'{self.URL}create/', {'company': str(w.company.pk), 'customer': str(self.customer.pk),
                                                   'lines': [{'item': str(w.pumping.pk), 'quantity': '1'}]},
                             format='json')
        pk = r.data['data']['id']
        r = self.client.post(f'{self.URL}{pk}/cancel/', {'reason': 'no'}, format='json')
        self.assertEqual(r.data['data']['status'], 'CANCELLED')
        self.assertEqual(self.client.get(f'{self.URL}00000000-0000-0000-0000-000000000000/detail/').status_code, 404)
        self.assertEqual(self.client.post(f'{self.URL}from-deliveries/', {'deliveries': []},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}order-lines/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}lookups/', {'company': 999}).status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}invoiceable-deliveries/', {'company': 999}).status_code, 400)
        with patch('sales.sales_invoice.views.service.mushak', side_effect=ValueError('x')):
            self.assertEqual(self.client.get(f'{self.URL}{pk}/mushak/').status_code, 400)
        with patch('sales.sales_invoice.views.SalesInvoiceViewSet.list_queryset', side_effect=ValueError('x')):
            self.assertEqual(self.client.get(f'{self.URL}fetch/').status_code, 400)
        with patch('sales.sales_invoice.views.SalesInvoiceViewSet.get_scoped', side_effect=ValueError('x')):
            self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 400)

    def test_from_order_over_http(self):
        w = self.w
        order = self.approve(self.order(order_type=SalesOrderType.SERVICE, warehouse=None,
                                        lines=[{'item': w.pumping, 'quantity': D('2')}]))
        r = self.client.post(f'{self.URL}from-order/', {'sales_order': str(order.pk), 'lines': [
            {'line': str(order.lines.get().pk), 'quantity': '2'}]}, format='json')
        self.assertEqual((r.status_code, r.data['data']['source']), (201, 'ORDER'), r.data)

    def test_permission_gates(self):
        pk = '00000000-0000-0000-0000-000000000000'
        gates = [('get', 'fetch/', 'view'), ('get', 'lookups/', 'view'), ('get', 'invoiceable-deliveries/', 'view'),
                 ('get', 'order-lines/', 'view'), ('get', f'{pk}/detail/', 'view'), ('get', f'{pk}/mushak/', 'view'),
                 ('post', 'create/', 'create'), ('post', 'from-deliveries/', 'create'),
                 ('post', 'from-order/', 'create'), ('put', f'{pk}/update/', 'update'),
                 ('delete', f'{pk}/delete/', 'delete'), ('post', f'{pk}/submit-approval/', 'submit'),
                 ('post', f'{pk}/reverse/', 'reverse'), ('post', f'{pk}/cancel/', 'cancel'),
                 ('get', f'{pk}/get-history/', 'audit-view'), ('get', 'get-model-history/', 'audit-view-model')]
        self.check_permission.return_value = False
        for method, path, perm in gates:
            with self.subTest(path):
                self.check_permission.reset_mock()
                self.assertEqual(getattr(self.client, method)(f'{self.URL}{path}').status_code, 403)
                self.assertEqual({(c.kwargs['feature'], c.kwargs['action'])
                                  for c in self.check_permission.call_args_list}, {('sales-invoices', perm)})
