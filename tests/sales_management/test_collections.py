"""Phase 3: collections (O-06) — receipt matching, advance reclass, FX, auto-match, VDS/AIT certificates."""
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import Account, Currency, JournalEntry
from accounting.receipt_management.models import ReceiptAllocation
from accounting.tax_management.models import TaxCode, TaxType
from customer_management.models import Customer
from customer_management.utils.customer_ledger import customer_entity
from customer_management.utils.customer_overview import customer_overview
from sales.receivables.models import ARSettlement, CertificateStatus, WithholdingCertificate
from sales.receivables.utils import settlement_service as ss
from sales.sales_invoice.models import SalesInvoice
from sales.sales_invoice.utils import invoice_service as inv
from sales.sales_order.utils import sales_order_service as so

from tests.sales_management.base import D, TODAY, APIMixin, voucher_lines
from tests.sales_management.test_invoice import InvoiceTestBase


class CollectionsTestBase(InvoiceTestBase):

    def receipt(self, amount, receipt_type='CUSTOMER', status='POSTED', customer=None, currency=None, fx_rate='1',
                allocations=()):
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.receipt_management.models import Receipt
        w = self.w
        bank = getattr(self, '_bank', None)
        if bank is None:
            bank = self._bank = BankAccount.objects.create(
                bank=Bank.objects.create(company=w.company, name='Trust Bank', short_name='TB', created_by=w.employee),
                company=w.company, tagged_ledger_account=w.bank, currency=w.currency, branch_name='Gulshan',
                account_number='0210', address='Dhaka', city='Dhaka', zip_code='1212', created_by=w.employee)
        receipt = Receipt.objects.create(
            company=w.company, receipt_type=receipt_type, receipt_date=TODAY, bank_account=bank, amount=D(amount),
            currency=currency or w.currency, fx_rate=D(fx_rate), status=status,
            payer_subsidiary_entity=customer_entity(customer or self.customer))
        for reference, value in allocations:
            ReceiptAllocation.objects.create(receipt=receipt, reference=reference, allocated_amount=D(value))
        return receipt

    def invoice(self, quantity='4'):
        order, delivery = self.delivered(deliver=quantity)
        return self.post(inv.create_from_deliveries([delivery], self.w.employee))

    def item(self, invoice):
        return ss.find_item(self.customer, 'invoice', invoice.pk)


class AllocationTests(CollectionsTestBase):

    def test_customer_receipt_already_in_ar_is_matched_without_a_voucher(self):
        invoice = self.invoice()                               # 2300
        receipt = self.receipt('1000')
        self.assertEqual([c.free for c in ss.receipt_credits(self.customer)], [D('1000')])
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '1000', self.w.employee)
        self.assertIsNone(settlement.journal_entry)
        self.assertEqual((settlement.from_advance, settlement.fx_difference), (D('0'), D('0')))
        invoice.refresh_from_db()
        self.assertEqual((invoice.settled_amount, invoice.payment_status), (D('1000'), 'PARTIALLY_PAID'))
        self.assertEqual(receipt.unapplied_amount, D('0'))
        allocation = receipt.allocations.get()
        self.assertEqual((allocation.target_object_id, allocation.reference), (str(invoice.pk), invoice.invoice_no))
        self.assertEqual(ss.receipt_credits(self.customer), [])
        self.assertEqual([i.open for i in ss.open_items(self.customer)], [D('1300')])

    def test_advance_receipt_is_reclassed_to_ar(self):
        w = self.w
        invoice = self.invoice()
        receipt = self.receipt('3000', 'ADVANCE')
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '2300', w.employee)
        entry = settlement.journal_entry
        self.assertEqual((entry.system_source, entry.status), ('AR_SETTLEMENT', 'SUBMITTED'))
        self.assertEqual(voucher_lines(entry), {w.advance.code: (D('2300'), D('0')), w.ar.code: (D('0'), D('2300'))})
        self.assertTrue(all(l.subsidiary_entity_type == 'CUSTOMER' for l in entry.lines.all()))
        self.assertEqual(settlement.from_advance, D('2300'))
        invoice.refresh_from_db()
        self.assertEqual(invoice.payment_status, 'PAID')
        self.assertEqual(ss.receipt_credit(receipt).free, D('700'))
        # The customer's AR control nets to zero: invoice 2300 Dr, settlement 2300 Cr.
        from accounting.models import JournalLine
        ar = JournalLine.objects.filter(account=w.ar, subsidiary_entity=customer_entity(self.customer))
        self.assertEqual(sum(l.debit - l.credit for l in ar), D('0'))

    def test_customer_receipt_part_allocated_at_posting_uses_its_advance_part(self):
        w = self.w
        invoice = self.invoice()
        receipt = self.receipt('1500', allocations=[('IPC-003', '1000')])   # 1000 to AR, 500 to advance
        credit = ss.receipt_credit(receipt)
        self.assertEqual((credit.free_ar, credit.free_advance), (D('0'), D('500')))
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '500', w.employee)
        self.assertEqual(voucher_lines(settlement.journal_entry),
                         {w.advance.code: (D('500'), D('0')), w.ar.code: (D('0'), D('500'))})

    def test_receipt_in_another_ar_account_moves_between_controls(self):
        w = self.w
        other_ar = Account.objects.create(company=w.company, code='SL011101', name='Retail receivables',
                                          account_type='ASSET', normal_balance='DEBIT',
                                          created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')
        invoice = self.invoice()
        receipt = self.receipt('500')
        receipt.ar_account = other_ar
        receipt.save(update_fields=['ar_account'])
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '500', w.employee)
        self.assertEqual(voucher_lines(settlement.journal_entry),
                         {other_ar.code: (D('500'), D('0')), w.ar.code: (D('0'), D('500'))})

    def test_fx_difference_is_realised(self):
        w = self.w
        usd = Currency.objects.create(company=w.company, code='USD', name='Dollar', symbol='$', precision=2)
        invoice = inv.save_direct(SalesInvoice(company=w.company), {
            'customer': self.customer, 'currency': usd, 'exchange_rate': D('110'),
            'lines': [{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('100'), 'tax_code': None}]}, w.employee)
        invoice = self.post(invoice)
        receipt = self.receipt('100', currency=usd, fx_rate='112')
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '100', w.employee)
        self.assertEqual(settlement.fx_difference, D('200'))
        self.assertEqual(voucher_lines(settlement.journal_entry), {
            w.ar.code: (D('200'), D('0')), self.fx_gain.code: (D('0'), D('200'))})
        loss_invoice = self.post(inv.save_direct(SalesInvoice(company=w.company), {
            'customer': self.customer, 'currency': usd, 'exchange_rate': D('110'),
            'lines': [{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('100'), 'tax_code': None}]},
            w.employee))
        cheap = self.receipt('100', currency=usd, fx_rate='108')
        settlement = ss.allocate(self.customer, self.item(loss_invoice), cheap, '100', w.employee)
        self.assertEqual(voucher_lines(settlement.journal_entry)[self.fx_loss.code], (D('200'), D('0')))

    def test_guards(self):
        w = self.w
        invoice = self.invoice()
        item = self.item(invoice)
        other = Customer.objects.create(company=w.company, customer_name='Someone else')
        usd = Currency.objects.create(company=w.company, code='USD', name='Dollar', symbol='$', precision=2)
        cases = (
            (self.receipt('10', status='APPROVED'), '10', 'only a posted receipt'),
            (self.receipt('10', customer=other), '10', 'was not received from'),
            (self.receipt('10', currency=usd), '10', 'is in USD'),
            (self.receipt('10'), '0', 'above zero'),
            (self.receipt('5000'), '2301', 'only 2,300.00 open'),
            (self.receipt('10'), '11', 'free to match'),
        )
        for receipt, amount, message in cases:
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                ss.allocate(self.customer, item, receipt, amount, w.employee)
        with self.assertRaisesMessage(ValidationError, 'not an open item'):
            ss.find_item(other, 'invoice', invoice.pk)

    def test_unallocate_restores_everything(self):
        w = self.w
        invoice = self.invoice()
        receipt = self.receipt('2300', 'ADVANCE')
        settlement = ss.allocate(self.customer, self.item(invoice), receipt, '2300', w.employee)
        ss.unallocate(settlement, w.employee, 'wrong invoice')
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, 'REVERSED')
        self.assertEqual(JournalEntry.objects.get(pk=settlement.journal_entry_id).status, 'ARCHIVED')
        self.assertFalse(receipt.allocations.exists())
        invoice.refresh_from_db()
        self.assertEqual((invoice.settled_amount, invoice.payment_status), (D('0'), 'UNPAID'))
        with self.assertRaisesMessage(ValidationError, 'already undone'):
            ss.unallocate(settlement, w.employee)

    def test_receipt_reversal_is_refused_while_matched(self):
        from accounting.receipt_management.utils.receipt_service import ReceiptService
        invoice = self.invoice()
        receipt = self.receipt('100')
        ss.allocate(self.customer, self.item(invoice), receipt, '100', self.w.employee)
        with self.assertRaisesMessage(ValidationError, 'Unallocate it under Collections'):
            ReceiptService().reverse(receipt, TODAY, 'bounced')

    def test_reversed_invoice_needs_unallocation_first(self):
        invoice = self.invoice()
        ss.allocate(self.customer, self.item(invoice), self.receipt('100'), '100', self.w.employee)
        with self.assertRaisesMessage(ValidationError, 'Unallocate them first'):
            inv.reverse_invoice(SalesInvoice.objects.get(pk=invoice.pk), self.w.employee, 'x')


class AdvanceAndAutoMatchTests(CollectionsTestBase):

    def test_order_advance_is_applied_when_the_invoice_is_approved(self):
        w = self.w
        order = self.open_order('4')
        receipt = self.receipt('1000', 'ADVANCE')
        link = so.link_advance(order, receipt, '1000', w.employee)
        self.assertEqual(ss.receipt_credit(receipt).free, D('0'))           # held for the order
        invoice = self.post(inv.create_from_deliveries([self.deliver(order, '4')], w.employee))
        link.refresh_from_db()
        self.assertEqual(link.adjusted_amount, D('1000'))
        invoice.refresh_from_db()
        self.assertEqual((invoice.settled_amount, invoice.payment_status), (D('1000'), 'PARTIALLY_PAID'))
        settlement = ARSettlement.objects.get(order_advance=link)
        self.assertEqual(settlement.source, 'ADVANCE')
        self.assertEqual(voucher_lines(settlement.journal_entry),
                         {w.advance.code: (D('1000'), D('0')), w.ar.code: (D('0'), D('1000'))})
        self.assertEqual(so.receipt_available(receipt), D('0'))
        with self.assertRaisesMessage(ValidationError, 'Only 0.00 of that order advance'):
            ss.allocate(self.customer, self.item(invoice), receipt, '1', w.employee, order_advance=link)
        ss.unallocate(settlement, w.employee)
        link.refresh_from_db()
        self.assertEqual(link.adjusted_amount, D('0'))

    def test_unposted_or_foreign_advances_are_skipped(self):
        w = self.w
        order = self.open_order('2')
        so.link_advance(order, self.receipt('300', 'ADVANCE', status='APPROVED'), '300', w.employee)
        invoice = self.post(inv.create_from_deliveries([self.deliver(order, '2')], w.employee))
        self.assertEqual(SalesInvoice.objects.get(pk=invoice.pk).settled_amount, D('0'))
        self.assertEqual(ss.apply_order_advances(SalesInvoice(customer=self.customer), w.employee), [])

    def test_auto_match_oldest_first(self):
        w = self.w
        first, second = self.invoice('2'), self.invoice('2')           # 1150 each
        SalesInvoice.objects.filter(pk=second.pk).update(due_date=TODAY)
        SalesInvoice.objects.filter(pk=first.pk).update(due_date=TODAY.replace(day=1) if TODAY.day > 1 else TODAY)
        r1, r2 = self.receipt('1000'), self.receipt('500', 'ADVANCE')
        plan = ss.auto_match(self.customer)
        self.assertEqual([(p['item']['number'], p['receipt'], p['amount']) for p in plan], [
            (first.invoice_no, r1.receipt_no, D('1000')), (first.invoice_no, r2.receipt_no, D('150')),
            (second.invoice_no, r2.receipt_no, D('350'))])
        self.assertFalse(ARSettlement.objects.exists())
        ss.auto_match(self.customer, w.employee, apply=True)
        self.assertEqual(SalesInvoice.objects.get(pk=first.pk).payment_status, 'PAID')
        self.assertEqual(SalesInvoice.objects.get(pk=second.pk).settled_amount, D('350'))
        self.assertEqual(ss.auto_match(self.customer), [])
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(sections['open_items']['rows'][0]['open'], D('800'))
        self.assertEqual(len(ss.settlements_for(first)), 2)


class IPCOpenItemTests(CollectionsTestBase):

    def test_ipc_tagged_with_the_customer_is_an_open_item(self):
        from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
        from project_management.models import Project
        from project_management.planning_and_forecasting.models.construction_billing import InterimPaymentCertificate
        from project_management.planning_and_forecasting.models.construction_contract import Contract
        w = self.w
        project = Project.objects.create(project_code='SLS-PRJ-IPC', project_name='Bridge')
        contract = Contract.objects.create(company=w.company, project=project, contract_no='CON-1', title='Bridge',
                                           customer=self.customer)
        ipc = InterimPaymentCertificate.objects.create(company=w.company, contract=contract, ipc_no='1',
                                                       net_certified_amount=D('5000'), period_to=TODAY)
        ipc.journal_entry = build_system_voucher(
            company=w.company, journal=w.sales_journal, date=TODAY, source='IPC', document=ipc, lines=[
                {'account': w.ar, 'debit': D('5000'), 'subsidiary_entity': customer_entity(self.customer)},
                {'account': w.revenue, 'credit': D('5000')}])
        ipc.save(update_fields=['journal_entry'])
        item = ss.find_item(self.customer, 'ipc', ipc.pk)
        self.assertEqual((item.number, item.open, item.ar_account), ('CON-1 / IPC 1', D('5000'), w.ar))
        ss.allocate(self.customer, item, self.receipt('2000'), '2000', w.employee)
        self.assertEqual(ss.find_item(self.customer, 'ipc', ipc.pk).open, D('3000'))


class CertificateTests(CollectionsTestBase):

    def certificate(self, invoice, amount='300', kind='VDS', **data):
        cert = WithholdingCertificate(company=self.w.company)
        return ss.save_certificate(cert, {
            'customer': self.customer, 'certificate_type': kind, 'certificate_no': f'M66-{kind}-{amount}',
            'certificate_date': TODAY, 'amount': D(amount),
            'allocations': [{'kind': 'invoice', 'id': invoice.pk, 'amount': amount}], **data}, self.w.employee)

    def test_vds_certificate_settles_the_invoice(self):
        w = self.w
        invoice = self.invoice()
        cert = self.certificate(invoice)
        self.assertTrue(cert.document_no.startswith('SLS-WHC-'))
        cert = ss.post_certificate(cert, w.employee)
        self.assertEqual(cert.status, CertificateStatus.POSTED)
        self.assertEqual(voucher_lines(cert.journal_entry), {w.vds.code: (D('300'), D('0')),
                                                             w.ar.code: (D('0'), D('300'))})
        invoice.refresh_from_db()
        self.assertEqual(invoice.settled_amount, D('300'))
        settlement = cert.settlements.get()
        with self.assertRaisesMessage(ValidationError, 'Reverse the withholding certificate'):
            ss.unallocate(settlement, w.employee)
        cert = ss.reverse_certificate(cert, w.employee, 'wrong amount')
        self.assertEqual(cert.status, CertificateStatus.REVERSED)
        invoice.refresh_from_db()
        self.assertEqual(invoice.settled_amount, D('0'))
        for call, message in ((lambda: ss.reverse_certificate(cert, w.employee, 'x'), 'Only a posted'),
                              (lambda: ss.post_certificate(cert, w.employee), 'Only a draft'),
                              (lambda: ss.save_certificate(cert, {}, w.employee), 'Only a draft'),
                              (lambda: ss.cancel_certificate(cert, w.employee), 'Only a draft')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                call()

    def test_ait_certificate_uses_its_tax_code_account(self):
        w = self.w
        code = TaxCode.objects.create(company=w.company, code='AIT3', name='AIT 3%', tax_type=TaxType.AIT_RECEIVABLE,
                                      rate=D('3'), gl_account=w.ait)
        invoice = self.invoice()
        cert = ss.post_certificate(self.certificate(invoice, '69', 'AIT', tax_code=code), w.employee)
        self.assertEqual(voucher_lines(cert.journal_entry)[w.ait.code], (D('69'), D('0')))
        vat = TaxCode.objects.create(company=w.company, code='V', name='V', tax_type=TaxType.VAT_OUTPUT, rate=1)
        with self.assertRaisesMessage(ValidationError, 'ait receivable'):
            self.certificate(invoice, '1', 'AIT', tax_code=vat)

    def test_certificate_validation(self):
        w = self.w
        invoice = self.invoice()
        cert = self.certificate(invoice)
        cert.allocations = [{'kind': 'invoice', 'id': str(invoice.pk), 'amount': '100'}]
        cert.save()
        with self.assertRaisesMessage(ValidationError, 'add up to 100.00'):
            ss.post_certificate(cert, w.employee)
        cert.allocations = []
        cert.save()
        with self.assertRaisesMessage(ValidationError, 'Say which invoices'):
            ss.post_certificate(cert, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Enter the amount'):
            ss.save_certificate(cert, {'amount': D('0')}, w.employee)
        from tests.sales_management.base import build_world
        foreign = Customer.objects.create(company=build_world('SL09', 'FRN').company, customer_name='Foreign')
        with self.assertRaisesMessage(ValidationError, 'another company'):
            ss.save_certificate(cert, {'customer': foreign}, w.employee)
        self.assertEqual(ss.cancel_certificate(cert, w.employee).status, CertificateStatus.CANCELLED)


class CollectionsAPITests(APIMixin, CollectionsTestBase):
    C = '/api/sales/collections/'
    W = '/api/sales/withholding-certificates/'

    def test_collections_over_http(self):
        invoice = self.invoice()
        receipt = self.receipt('1000')
        r = self.client.get(f'{self.C}customer/', {'customer': self.customer.pk})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((len(r.data['data']['open_items']), len(r.data['data']['credits'])), (1, 1))
        r = self.client.post(f'{self.C}allocate/', {'customer': str(self.customer.pk), 'kind': 'invoice',
                                                   'target': str(invoice.pk), 'receipt': str(receipt.pk),
                                                   'amount': '400'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        settlement = r.data['data']['settlements'][0]
        self.assertTrue(settlement['can_unallocate'])
        r = self.client.post(f'{self.C}auto-match/', {'customer': str(self.customer.pk)}, format='json')
        self.assertEqual((r.status_code, len(r.data['data']['plan'])), (200, 1), r.data)
        r = self.client.post(f'{self.C}auto-match/', {'customer': str(self.customer.pk), 'apply': True},
                             format='json')
        self.assertEqual(r.data['data']['open_items'][0]['open'], D('1300'))
        r = self.client.post(f'{self.C}{settlement["id"]}/unallocate/', {'reason': 'x'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(f'{self.C}allocate/', {'customer': str(self.customer.pk), 'target': str(invoice.pk),
                                                   'receipt': '00000000-0000-0000-0000-000000000000',
                                                   'amount': '1'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(f'{self.C}customer/', {'customer': 'x'}).status_code, 400)
        self.assertEqual(self.client.post(f'{self.C}auto-match/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'{self.C}{settlement["id"]}/unallocate/').status_code, 400)

    def test_certificates_over_http(self):
        w = self.w
        invoice = self.invoice()
        body = {'company': str(w.company.pk), 'customer': str(self.customer.pk), 'certificate_type': 'VDS',
                'certificate_no': 'M66-1', 'certificate_date': str(TODAY), 'amount': '300',
                'allocations': [{'kind': 'invoice', 'id': str(invoice.pk), 'amount': '300'}]}
        r = self.client.post(f'{self.W}create/', body, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        r = self.client.put(f'{self.W}{pk}/update/', {'notes': 'scan attached'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['notes']), (200, 'scan attached'), r.data)
        r = self.client.post(f'{self.W}{pk}/post/')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'POSTED'), r.data)
        self.assertTrue(r.data['data']['voucher_no'])
        self.assertEqual(self.client.get(f'{self.W}{pk}/detail/').status_code, 200)
        r = self.client.get(f'{self.W}fetch/', {'customer': self.customer.pk, 'status': 'POSTED', 'search': 'M66'})
        self.assertEqual(len(r.data['results']), 1)
        r = self.client.get(f'{self.W}lookups/', {'company': w.company.pk})
        self.assertEqual(r.status_code, 200)
        r = self.client.post(f'{self.W}{pk}/reverse/', {'reason': 'dup'}, format='json')
        self.assertEqual(r.data['data']['status'], 'REVERSED')
        self.assertEqual(self.client.get(f'{self.W}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.W}get-model-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.C}get-model-history/').status_code, 200)
        from audit.models import CRUDLog
        self.assertEqual(set(CRUDLog.objects.filter(object_id=str(pk)).values_list('operation', flat=True)) >=
                         {'post withholding certificate', 'reverse withholding certificate'}, True)
        r = self.client.post(f'{self.W}create/', {**body, 'certificate_no': 'M66-2', 'customer': None},
                             format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f'{self.W}create/', {'company': str(w.company.pk)}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f'{self.W}create/', {**body, 'certificate_no': 'M66-3'}, format='json')
        r = self.client.post(f'{self.W}{r.data["data"]["id"]}/cancel/')
        self.assertEqual(r.data['data']['status'], 'CANCELLED')
        self.assertEqual(self.client.get(f'{self.W}00000000-0000-0000-0000-000000000000/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.W}lookups/', {'company': 999}).status_code, 400)
        with patch('sales.receivables.views.WithholdingCertificateViewSet.scoped', side_effect=ValueError('x')):
            self.assertEqual(self.client.get(f'{self.W}fetch/').status_code, 400)

    def test_permission_gates(self):
        pk = '00000000-0000-0000-0000-000000000000'
        gates = [('get', f'{self.C}customer/', 'view'), ('post', f'{self.C}allocate/', 'allocate'),
                 ('post', f'{self.C}auto-match/', 'allocate'), ('post', f'{self.C}{pk}/unallocate/', 'allocate'),
                 ('get', f'{self.W}fetch/', 'view'), ('get', f'{self.W}lookups/', 'view'),
                 ('get', f'{self.W}{pk}/detail/', 'view'), ('post', f'{self.W}create/', 'certificate'),
                 ('put', f'{self.W}{pk}/update/', 'certificate'), ('post', f'{self.W}{pk}/post/', 'post-certificate'),
                 ('post', f'{self.W}{pk}/reverse/', 'reverse-certificate'),
                 ('post', f'{self.W}{pk}/cancel/', 'cancel-certificate'),
                 ('get', f'{self.C}{pk}/get-history/', 'audit-view'), ('get', f'{self.C}get-model-history/', 'audit-view-model'),
                 ('get', f'{self.W}{pk}/get-history/', 'audit-view'), ('get', f'{self.W}get-model-history/', 'audit-view-model')]
        self.check_permission.return_value = False
        for method, url, perm in gates:
            with self.subTest(url):
                self.check_permission.reset_mock()
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
                self.assertEqual({(c.kwargs['feature'], c.kwargs['action'])
                                  for c in self.check_permission.call_args_list}, {('collections', perm)})
