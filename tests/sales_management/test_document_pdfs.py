"""X-07: server PDFs for the sales documents — endpoints, gates, scoping, and what each print says."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError

from sales.common.reports import document_pdf as dp
from sales.common.reports import documents as docs
from sales.receivables.utils import ar_open_items as aro
from sales.sales_order.models import SalesOrderType
from sales.sales_return.utils import note_service
from sales.sales_setup.models import SalesAccountingConfig

from tests.sales_management.base import D, TODAY, APIMixin, build_world
from tests.sales_management.test_receivables_revenue import RevenueTestBase

LOGO = 'requisition_management.reports.requisition.pdf_export_utils.RequisitionPDFExportUtil._fetch_company_logo_bytes'
SIGNERS = 'sales.common.reports.documents.signature_boxes'
HOSTILE = 'Bring <b>tools</b> & "PPE" — R&D <script>'


class DocumentPDFBase(APIMixin, RevenueTestBase):

    def setUp(self):
        super().setUp()
        for target, value in ((LOGO, None), (SIGNERS, [])):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        SalesAccountingConfig.objects.filter(company=self.w.company).update(vat_registration_no='000123456-0101')

    def assertPDF(self, response, name):
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertTrue(response['Content-Disposition'].startswith(f'inline; filename="{name}'),
                        response['Content-Disposition'])

    def denied(self, url):
        self.check_permission.return_value = False
        try:
            return self.client.get(url).status_code
        finally:
            self.check_permission.return_value = True


class SalesDocumentPDFTests(DocumentPDFBase):

    def test_quotation_draft_prints_under_a_banner_and_approved_does_not(self):
        draft = self.quotation(terms=HOSTILE, notes='Line one\nLine two')
        url = f'/api/sales/quotations/{draft.pk}/pdf/'
        self.assertPDF(self.client.get(url), f'Quotation-{draft.quotation_no}')
        ctx = docs.quotation(None, draft)
        self.assertEqual(ctx['banner'], 'DRAFT — not a final document')
        self.assertEqual(ctx['company']['bin'], '000123456-0101')
        self.assertEqual(len(ctx['tables'][0]['rows']), 2)
        self.assertEqual(ctx['totals_rows'][-1], (f'Total (BDT)', dp.money(draft.grand_total), True))
        self.assertTrue(ctx['amount_in_words'].endswith('Only'))
        self.assertIn(('Terms & Conditions', HOSTILE), ctx['texts'])
        approved = self.approved_quotation()
        self.assertIsNone(docs.quotation(None, approved)['banner'])
        # the export gate, not view
        self.assertEqual(self.denied(url), 403)
        self.assertIn('export', str(self.check_permission.call_args))

    def test_sales_order_confirmation_and_proforma(self):
        order = self.open_order(advance_percent=D('20'), terms=HOSTILE)
        self.assertPDF(self.client.get(f'/api/sales/sales-orders/{order.pk}/pdf/'),
                       f'Sales-Order-Confirmation-{order.order_no}')
        self.assertPDF(self.client.get(f'/api/sales/sales-orders/{order.pk}/proforma-pdf/'),
                       f'Proforma-Invoice-{order.order_no}')
        ctx = docs.sales_order(None, order)
        self.assertIsNone(ctx['banner'])
        self.assertIn('Advance Requested', ctx['info'])
        pro = docs.proforma(None, order)
        labels = [row[0] for row in pro['totals_rows']]
        self.assertEqual(labels[-3:], ['Advance requested', 'Advance received', 'Advance still due'])
        self.assertEqual(pro['signatories'], [])
        cancelled = self.order()
        cancelled.status = 'CANCELLED'
        self.assertEqual(docs.sales_order(None, cancelled)['banner'], 'CANCELLED')

    def test_proforma_refused_for_an_own_project_order(self):
        order = self.open_order()
        type(order).objects.filter(pk=order.pk).update(order_type=SalesOrderType.INTERNAL_PROJECT)
        r = self.client.get(f'/api/sales/sales-orders/{order.pk}/proforma-pdf/')
        self.assertEqual(r.status_code, 400)
        self.assertIn('no proforma', r.data['error'])

    def test_delivery_challan(self):
        order = self.open_order()
        delivery = self.deliver(order, '4', ticket_no='TT-9', driver_name='Karim & Sons', ship_to=self.site)
        self.assertPDF(self.client.get(f'/api/sales/deliveries/{delivery.pk}/pdf/'),
                       f'Delivery-Challan-{delivery.delivery_no}')
        ctx = docs.challan(None, delivery)
        self.assertIsNone(ctx['banner'])
        self.assertEqual((ctx['info']['Vehicle No'], ctx['info']['Truck Ticket'], ctx['info']['Driver']),
                         ('DM-11-2233', 'TT-9', 'Karim & Sons'))
        self.assertEqual([p[0] for p in ctx['parties']], ['Customer', 'Deliver To'])
        self.assertEqual(ctx['tables'][0]['rows'][0][4], '4.000')
        self.assertEqual(len(ctx['sign_lines']), 3)
        draft = self.deliver(order, '1', dispatch=False)
        self.assertEqual(docs.challan(None, draft)['banner'], 'DRAFT — not a final document')

    def test_mushak_tax_invoice(self):
        invoice = self.invoice('4')
        self.assertPDF(self.client.get(f'/api/sales/invoices/{invoice.pk}/pdf/'), f'Mushak-6.3-{invoice.invoice_no}')
        ctx = docs.mushak(None, invoice)
        self.assertTrue(ctx['landscape'])
        self.assertIn('Rule 40', ctx['heading_lines'][1])
        self.assertIsNone(ctx['banner'])
        seller, buyer = ctx['parties']
        self.assertIn('BIN: 000123456-0101', seller[1])
        self.assertEqual(ctx['tables'][0]['totals'][-1], dp.money(invoice.grand_total))
        self.assertEqual(ctx['info']['Vehicle No'], 'DM-11-2233')
        SalesAccountingConfig.objects.filter(company=self.w.company).update(vat_registration_no='')
        self.assertIn('BIN: not set', docs.mushak(None, invoice)['parties'][0][1])

    def test_credit_note(self):
        invoice = self.invoice('4')
        note = note_service.credit_note_from_invoice(invoice, self.w.employee, header={'notes': HOSTILE})
        self.assertPDF(self.client.get(f'/api/sales/credit-notes/{note.pk}/pdf/'), f'Credit-Note-{note.note_no}')
        ctx = docs.credit_note(None, note)
        self.assertEqual(ctx['info']['Against Invoice'], invoice.invoice_no)
        self.assertEqual(ctx['banner'], 'DRAFT — not a final document')
        self.assertEqual([p[0] for p in ctx['parties']], ['Bill To'])

    def test_statement(self):
        invoice = self.invoice('4')
        self.post_all()
        url = '/api/sales/receivables/statement/pdf/'
        params = {'customer': self.customer.pk, 'date_from': date(TODAY.year, 1, 1).isoformat(),
                  'date_to': TODAY.isoformat()}
        self.assertPDF(self.client.get(url, params), f'Statement-{self.customer.customer_code}')
        ctx = docs.statement(None, self.customer, date(TODAY.year, 1, 1), TODAY)
        ledger = ctx['tables'][0]
        self.assertEqual(ledger['rows'][0][2], 'Opening balance')
        self.assertEqual(ledger['totals'][-1], dp.money(invoice.grand_total))
        self.assertEqual([t['title'] for t in ctx['tables']][1:], [f'Ageing of open items on {dp.day(TODAY)}',
                                                                   'Open items'])
        self.assertEqual(self.client.get(url, {**params, 'date_from': 'not-a-date'}).status_code, 400)
        self.assertEqual(self.client.get(url, {**params, 'date_from': '2999-01-01'}).status_code, 400)
        self.assertEqual(self.client.get(url, {**params, 'customer': '00000000-0000-0000-0000-000000000000'})
                         .status_code, 404)
        self.assertEqual(self.denied(f'{url}?customer={self.customer.pk}'), 403)

    def test_dunning_letter(self):
        self.backdate(self.invoice('4'), 60, -45)
        log = aro.log_reminder(self.customer, 3, self.w.employee, note=HOSTILE)
        self.assertPDF(self.client.get(f'/api/sales/receivables/dunning/{log.pk}/letter-pdf/'),
                       f'Payment-Reminder-{self.customer.customer_code}')
        ctx = docs.dunning_letter(None, log)
        self.assertEqual(ctx['letter']['body'], [aro.LETTER_OPENINGS[3], HOSTILE])
        self.assertEqual(ctx['tables'][0]['totals'][-1], dp.money(log.overdue_amount))
        self.assertEqual(aro.dunning_dict(log)['opening'], aro.LETTER_OPENINGS[3])
        self.assertEqual(self.client.get('/api/sales/receivables/dunning/00000000-0000-0000-0000-000000000000/'
                                         'letter-pdf/').status_code, 404)

    def test_another_companys_document_is_not_found(self):
        other = build_world('SL99', 'OTH', 'Other Co')
        quotation = self.quotation()
        type(quotation).objects.filter(pk=quotation.pk).update(company=other.company)
        r = self.client.get(f'/api/sales/quotations/{quotation.pk}/pdf/')
        self.assertEqual(r.status_code, 404)

    def test_builder_failure_is_a_500(self):
        quotation = self.quotation()
        with patch('sales.common.reports.documents.quotation', side_effect=RuntimeError('boom')):
            r = self.client.get(f'/api/sales/quotations/{quotation.pk}/pdf/')
        self.assertEqual(r.status_code, 500)
        self.assertIn('boom', r.data['error'])


class DocumentPDFHelperTests(RevenueTestBase):

    def test_formatting(self):
        self.assertEqual(dp.money(D('-1234.5')), '(1,234.50)')
        self.assertEqual((dp.money(None), dp.money(''), dp.money('x')), ('—', '—', 'x'))
        self.assertEqual(dp.qty(D('2')), '2.000')
        self.assertEqual((dp.rate(D('15.000')), dp.rate(D('7.5')), dp.rate(None), dp.rate('abc')),
                         ('15%', '7.5%', '—', 'abc'))
        self.assertEqual((dp.day(date(2026, 11, 17)), dp.day(None), dp.day('2026'), dp.day('2026-09-18')),
                         ('17 Nov 2026', '—', '2026', '18 Sep 2026'))
        self.assertEqual((dp.when(None), dp.when('x')), ('—', 'x'))
        from django.utils import timezone
        self.assertRegex(dp.when(timezone.now()), r'\d{2} \w{3} \d{4} \d{2}:\d{2} [AP]M')
        self.assertEqual((dp.text(None), dp.text(3)), ('—', '3'))
        self.assertEqual(dp.safe_file_name('Credit Note', 'CN/26 11#1'), 'Credit-Note-CN-26-11-1')
        self.assertEqual(dp.safe_file_name(), 'document')
        self.assertEqual(dp.amount_in_words(Decimal('1000.50'), None), 'Taka One Thousand and Fifty Paisa Only')

    def test_banner(self):
        self.assertIsNone(docs.banner('POSTED', 'Posted', ('POSTED',)))
        self.assertEqual(docs.banner('REVERSED', 'Reversed', ('POSTED',), ('REVERSED',)), 'REVERSED')
        self.assertEqual(docs.banner('PENDING_APPROVAL', 'Pending approval', ('POSTED',)),
                         'PENDING APPROVAL — not a final document')

    def test_letterhead_falls_back_to_the_company_address(self):
        head = dp.company_letterhead(self.w.company)
        self.assertEqual(head['name'], self.w.company.company_legal_name or self.w.company.company_name)
        self.assertEqual(head['vat_address'], head['address'])
        SalesAccountingConfig.objects.filter(company=self.w.company).update(vat_registered_address='VAT Road 1')
        self.assertEqual(dp.company_letterhead(self.w.company)['vat_address'], 'VAT Road 1')

    def test_signature_boxes_print_every_layer_top_first(self):
        details = {1: [{'status': 'Approved', 'action_at': 'today', 'sequence_approver_informtion': {
            'full_name': 'Assigned', 'comments': 'ok'}, 'action_by_information': {'full_name': 'Override Boss'}}],
                   2: [{'status': 'Pending', 'sequence_approver_informtion': {'full_name': 'Next', 'id': 'E2'},
                        'action_by_information': {}}]}
        target = 'system_manager.signatory_layer.erp_signatory_approval.utils.ERPSignatoryApprovalUtils.' \
                 'get_signatory_details'
        with patch(target, return_value=details):
            boxes = dp.signature_boxes(None, object())
        self.assertEqual([(b['status'], b['full_name']) for b in boxes],
                         [('Pending', 'Next'), ('Approved', 'Override Boss')])
        self.assertEqual(boxes[1]['comments'], 'ok')
        with patch(target, side_effect=RuntimeError('engine down')):
            self.assertEqual(dp.signature_boxes(None, object()), [])

    def test_currency_code_falls_back_when_no_base_currency(self):
        quotation = self.quotation()
        with patch('accounting.journal.util_funcs.system_voucher_builder.base_currency', side_effect=ValidationError('x')):
            self.assertEqual(docs.currency_code(quotation), 'BDT')

    def test_render_every_layout_block(self):
        """One context with every optional block, rendered for real (no logo)."""
        ctx = {'company': {'name': 'A & B Ltd', 'address': 'Road <1>', 'bin': '1', 'reference_id': ''},
               'document_title': 'Test', 'document_no': 'T-1', 'heading_lines': ['Gov & Co', ''], 'banner': 'DRAFT', 'file_name': 'T-1',
               'parties': [('To', ['X & Y', '', 'Addr'])], 'info': {'BIN': '1', 'Narration': 'long & text'},
               'info_full_width': ('Narration',),
               'letter': {'date': 'today', 'to': ['X', ''], 'subject': 'S & T', 'salutation': 'Dear',
                          'body': ['One\nTwo', ''], 'closing': ['Yours', '', 'Me']},
               'tables': [{'title': 'Empty', 'columns': ['A'], 'rows': []},
                          {'title': 'Rows', 'columns': ['A', 'B'], 'rows': [['x', None], ['<y>', 2]],
                           'aligns': 'lr', 'weights': [1], 'totals': ['T', '3']}],
               'totals_rows': [('Total', '3', True)], 'amount_in_words': 'Three Only',
               'texts': [('Terms', 'a & b'), ('Empty', '  ')], 'signatories': [{'status': 'Pending',
                                                                              'full_name': 'S'}],
               'sign_lines': ['One', 'Two'], 'notes': ['note & more'], 'landscape': True}
        with patch(LOGO, return_value=None):
            response = dp.render(None, ctx)
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertEqual(response['Content-Disposition'], 'inline; filename="T-1.pdf"')


class DocumentPDFOptionalBlockTests(RevenueTestBase):
    """The rows a document only prints when it has them."""

    def test_optional_rows(self):
        from accounting.journal.util_funcs.system_voucher_builder import base_currency
        from customer_management.models import Customer
        from sales.delivery.models import DeliveryLine
        from sales.sales_order.models import SalesOrder

        quotation = self.quotation(ship_to=self.site, header_discount_percent=D('10'))
        quotation.currency = base_currency(self.w.company)
        ctx = docs.quotation(None, quotation)
        self.assertEqual([p[0] for p in ctx['parties']], ['Bill To', 'Ship To'])
        self.assertEqual(ctx['totals_rows'][1][0], 'Discount')
        self.assertEqual(docs.currency_code(quotation), quotation.currency.code)

        order = self.open_order()
        SalesOrder.objects.filter(pk=order.pk).update(amendment_no=2)
        self.assertEqual(docs.sales_order(None, SalesOrder.objects.get(pk=order.pk))['info']['Amendment'], 2)
        self.assertEqual([r[0] for r in docs.proforma(None, order)['totals_rows']][-1], f'Total (BDT)')

        delivery = self.deliver(order, '2')
        DeliveryLine.objects.filter(delivery=delivery).update(serial_numbers=['S-1', 'S-2'])
        self.assertEqual(docs.challan(None, delivery)['tables'][0]['rows'][0][-1], 'S-1, S-2')

        quiet = Customer.objects.create(company=self.w.company, customer_name='Quiet Buyer')
        ctx = docs.statement(None, quiet, TODAY, TODAY)
        self.assertEqual([t['title'] for t in ctx['tables']], [f'Account activity {dp.day(TODAY)} to {dp.day(TODAY)}'])
