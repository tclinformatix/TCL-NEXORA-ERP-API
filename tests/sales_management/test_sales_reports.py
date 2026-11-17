"""Phase 4c: the sales report hub (X-01) — every report's figures against a hand-built book."""
from datetime import date, timedelta

from customer_management.models import Customer, CustomerAddress
from sales.pricing.utils import price_list_service as pls
from sales.quotation.models import LostReason
from sales.quotation.utils import quotation_service as qsvc
from sales.receivables.utils import settlement_service as ss
from sales.reports.base.documents import billing_documents, billing_lines, customer_region
from sales.reports.catalogue.registry import FILTER_DEFINITIONS, REPORTS
from sales.reports.dso.utils import dso, dso_figures
from sales.reports.collection_efficiency.utils import cei, collection_figures
from sales.reports.urls import REPORT_VIEWSETS
from sales.sales_order.utils import sales_order_service as so
from sales.sales_return.models import CreditNoteReason
from sales.sales_return.utils import note_service as ns

from accounting.models import JournalEntry
from tests.sales_management.base import D, TODAY, APIMixin
from tests.sales_management.test_returns import ReturnsTestBase

PERIOD = {'date_from': str(TODAY - timedelta(days=29)), 'date_to': str(TODAY)}


class ReportBookBase(ReturnsTestBase):
    """
    One customer's book, today:
      SO-1 10 cement @500, 4 delivered and invoiced (2000 + 300 VAT = 2300), 6 open;
      credit note for 2 (1000 + 150 = 1150), applied to the invoice; receipt 500 matched;
      SO-2 10 cement, 3 delivered and not invoiced (1500), 7 open.
    Open AR 2300 − 1150 − 500 = 650. Net sales 1000, VAT 150. Backlog 13 × 500 = 6500.
    """

    def book(self):
        w = self.w
        CustomerAddress.objects.create(customer=self.customer, address_type='BILLING', address_line='Gulshan',
                                       district='Dhaka North', is_default=True)
        self.delivery, self.invoice_ = self.invoiced('4')
        note = ns.credit_note_from_invoice(self.invoice_, w.employee, [{'invoice_line': self.invoice_.lines.get().pk,
                                                                        'quantity': '2'}],
                                           {'reason': CreditNoteReason.PRICE_ADJUSTMENT})
        self.note = self.post_note(note)
        receipt = self.receipt('500')
        ss.allocate(self.customer, self.item(self.invoice_), receipt, D('500'), w.employee)
        self.order2 = self.open_order('10')
        self.deliver(self.order2, '3')
        JournalEntry.objects.filter(company=w.company, status='SUBMITTED').update(status='POSTED')


class DocumentRowTests(ReportBookBase):

    def test_documents_lines_and_region(self):
        self.book()
        docs = billing_documents(self.w.company, TODAY, TODAY)
        self.assertEqual([(d['kind'], d['net'], d['tax'], d['total']) for d in docs],
                         [('invoice', D('2000'), D('300'), D('2300')),
                          ('credit_note', D('-1000'), D('-150'), D('-1150'))])
        self.assertEqual(docs[0]['salesperson'], '')
        lines = billing_lines(self.w.company, TODAY, TODAY, item=self.w.cement)
        self.assertEqual([(l['quantity'], l['net'], l['region'], l['item_category']) for l in lines],
                         [(D('4'), D('2000'), 'Dhaka North', 'Goods'), (D('-2'), D('-1000'), 'Dhaka North', 'Goods')])
        self.assertEqual(billing_lines(self.w.company, TODAY, TODAY, item=self.w.sand), [])
        self.assertEqual(billing_documents(self.w.company, TODAY, TODAY, kinds=['debit_note']), [])
        cache = {}
        self.assertEqual(customer_region(self.customer, cache), 'Dhaka North')
        self.assertEqual(customer_region(self.customer, cache), 'Dhaka North')

    def test_salesperson_falls_back_to_the_customer(self):
        self.customer.salesperson = self.w.approver
        self.customer.save(update_fields=['salesperson'])
        self.book()
        docs = billing_documents(self.w.company, TODAY, TODAY, salesperson=self.w.approver)
        self.assertEqual({d['salesperson'] for d in docs}, {self.w.approver.employee_full_name})
        self.assertEqual(billing_documents(self.w.company, TODAY, TODAY, salesperson=self.w.employee), [])

    def test_dso_and_cei_figures(self):
        self.book()
        start = TODAY - timedelta(days=29)
        overall, rows = dso_figures(self.w.company, start, TODAY)
        self.assertEqual((overall['open'], overall['billed'], overall['days']), (D('650'), D('1150'), 30))
        self.assertEqual(overall['dso'], D('17.0'))            # 650 / 1150 × 30 = 16.96
        self.assertEqual(rows[0]['dso'], D('17.0'))
        self.assertIsNone(dso(D('10'), D('0'), 30))
        f = collection_figures(self.w.company, start, TODAY)
        self.assertEqual((f['opening'], f['billed'], f['closing'], f['closing_current'], f['collected']),
                         (D('0'), D('1150'), D('650'), D('650'), D('500')))
        self.assertEqual(f['cei'], D('100.0'))                 # nothing that fell due is still open
        self.assertEqual(cei(D('1000'), D('0'), D('600'), D('100')), D('44.4'))
        self.assertIsNone(cei(D('0'), D('0'), D('0'), D('0')))


class ReportPreviewTests(APIMixin, ReportBookBase):

    def preview(self, slug, status=200, **params):
        response = self.client.get(f'/api/sales/reports/{slug}/preview/',
                                   {'company_id': str(self.w.company.pk), **params})
        self.assertEqual(response.status_code, status, response.content[:500])
        return response.json()

    @staticmethod
    def section(data, header):
        return next(s for s in data['sections'] if s.get('header') == header)

    @staticmethod
    def cards(data):
        return {c['label']: c['value'] for c in data['sections'][0]['items']}

    def test_sales_register_ties_to_the_ledger(self):
        self.book()
        data = self.preview('sales-register', **PERIOD)
        rows = self.section(data, 'Register')['rows']
        self.assertEqual([(r['number'], r['net'], r['total']) for r in rows],
                         [(self.invoice_.invoice_no, 2000.0, 2300.0),
                          (self.note.note_no, -1000.0, -1150.0)])
        self.assertEqual(self.cards(data)['Net Sales'], '1,000.000')
        self.assertIn('Difference: 0.000', self.section(data, 'Tie-out to the general ledger')['text'])
        only_notes = self.preview('sales-register', document_kind='credit_note', **PERIOD)
        self.assertEqual(len(self.section(only_notes, 'Register')['rows']), 1)

    def test_sales_analysis_by_each_dimension(self):
        self.book()
        by_item = self.preview('sales-analysis', group_by='item', **PERIOD)
        groups = self.section(by_item, 'Net sales by item')['rows']
        self.assertEqual([(g['label'], g['net'], g['quantity'], g['documents']) for g in groups],
                         [('Cement', 1000.0, 2.0, 2)])
        for dimension, label in (('region', 'Dhaka North'), ('customer', 'Roads Dept'),
                                 ('salesperson', 'Unspecified'), ('item_category', 'Goods'),
                                 ('month', TODAY.strftime('%b %Y'))):
            data = self.preview('sales-analysis', group_by=dimension, **PERIOD)
            breakdown = next(s for s in data['sections'] if s['kind'] == 'breakdown')
            top = max(breakdown['rows'], key=lambda g: g['net'])
            self.assertEqual(top['label'], label, dimension)
        self.assertIn("'group_by' must be one of", self.preview('sales-analysis', 400, group_by='colour')['error'])

    def test_month_trend_keeps_empty_months(self):
        from sales.reports.sales_analysis.utils import period_months
        self.assertEqual(period_months(date(2026, 11, 15), date(2027, 2, 1)),
                         ['Nov 2026', 'Dec 2026', 'Jan 2027', 'Feb 2027'])
        self.book()
        start = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
        data = self.preview('sales-analysis', group_by='month', date_from=str(start), date_to=str(TODAY))
        rows = self.section(data, 'Net sales by month')['rows']
        self.assertEqual([r['label'] for r in rows], [start.strftime('%b %Y'), TODAY.strftime('%b %Y')])
        self.assertEqual(rows[0]['net'], 0.0)
        self.assertEqual(self.cards(data)['Months'], '1')

    def test_output_vat_register_ties_to_the_vat_account(self):
        self.book()
        data = self.preview('output-vat-register', **PERIOD)
        rows = self.section(data, 'Sales book')['rows']
        self.assertEqual([r['tax'] for r in rows], [300.0, -150.0])
        self.assertEqual(rows[0]['vds'], 0.0)
        self.assertIn('Difference: 0.000', self.section(data, 'Tie-out to the general ledger')['text'])
        self.assertEqual(self.cards(data)['Output VAT'], '150.000')

    def test_note_register(self):
        self.book()
        data = self.preview('note-register', **PERIOD)
        row = self.section(data, 'Notes')['rows'][0]
        self.assertEqual((row['number'], row['total'], row['applied'], row['open'], row['invoice']),
                         (self.note.note_no, 1150.0, 1150.0, 0.0, self.invoice_.invoice_no))
        self.assertEqual(self.preview('note-register', note_kind='debit_note', **PERIOD)['sections'][3]['rows'], [])
        self.assertEqual(self.preview('note-register', 400, note_kind='memo')['error'],
                         "'note_kind' must be one of ['credit_note', 'debit_note'].")

    def test_backlog_deliveries_and_dni(self):
        self.book()
        backlog = self.preview('open-orders')
        rows = self.section(backlog, 'Open lines')['rows']
        self.assertEqual(sorted(r['open_qty'] for r in rows), [6.0, 7.0])
        self.assertEqual(self.cards(backlog)['Backlog Value'], '6,500.000')
        deliveries = self.preview('delivery-register', **PERIOD)
        self.assertEqual(len(self.section(deliveries, 'Deliveries')['rows']), 2)
        self.assertEqual(self.cards(deliveries)['Awaiting Invoice (lines)'], '1')
        self.assertEqual(self.preview('delivery-register', delivery_status='DRAFT', **PERIOD)['sections'][2]['rows'],
                         [])
        dni = self.preview('delivered-not-invoiced')
        self.assertEqual([(r['quantity'], r['amount']) for r in self.section(dni, 'Delivered, not invoiced')['rows']],
                         [(3.0, 1500.0)])
        # supply to an own project is never invoiced, so it is not "awaiting invoice"
        from sales.sales_order.models import SalesOrder, SalesOrderType
        SalesOrder.objects.filter(company=self.w.company).update(order_type=SalesOrderType.INTERNAL_PROJECT)
        self.assertEqual(self.cards(self.preview('delivery-register', **PERIOD))['Awaiting Invoice (lines)'], '0')

    def test_receivables_reports_agree(self):
        self.book()
        ageing = self.preview('ar-ageing')
        self.assertEqual(self.cards(ageing)['Total Open'], '650.000')
        self.assertEqual(self.section(ageing, 'By customer')['rows'][0]['current'], 650.0)
        one = self.preview('ar-ageing', customer=str(self.customer.pk))
        self.assertEqual(self.section(one, 'Open items')['rows'][0]['number'], self.invoice_.invoice_no)
        statement = self.preview('customer-statement', **PERIOD)
        tie = self.section(statement, 'Tie-out — statement vs ageing')['rows'][0]
        # The fixture's receipt never posted a voucher, so the ledger still holds its 500: the tie-out names it.
        self.assertEqual((tie['closing'], tie['ageing_net'], tie['difference']), (1150.0, 650.0, 500.0))
        self.assertEqual(self.cards(self.preview('dso', **PERIOD))['DSO (days)'], '17.0')
        cei_data = self.preview('collection-efficiency', **PERIOD)
        self.assertEqual(self.cards(cei_data)['Collection Effectiveness'], '100.0%')
        sources = {r['source']: r['amount'] for r in self.section(cei_data, 'Settled in the period, by how')['rows']}
        self.assertEqual(sources, {'Credit note': 1150.0, 'Receipt': 500.0})

    def test_quotation_conversion(self):
        w = self.w
        won = self.approved_quotation()
        so.create_from_quotation(won, w.employee)
        lost = self.approved_quotation()
        qsvc.mark_lost(lost, w.employee, LostReason.PRICE)
        self.quotation()                                      # still a draft: open
        data = self.preview('quotation-conversion', **PERIOD)
        cards = self.cards(data)
        self.assertEqual((cards['Quotations'], cards['Won'], cards['Lost'], cards['Win Rate']),
                         ('3', '1', '1', '50.0%'))
        reasons = self.section(data, 'Why quotations were lost')['rows']
        self.assertEqual((reasons[0]['reason'], reasons[0]['count']), ('Price too high', 1))
        rows = {r['number']: r for r in self.section(data, 'Quotations')['rows']}
        self.assertEqual(rows[won.quotation_no]['ordered_value'], rows[won.quotation_no]['value'])
        by_person = self.section(data, 'Conversion by salesperson')['rows'][0]
        self.assertEqual((by_person['label'], by_person['win_rate']), ('Unassigned', 50.0))

    def test_price_list_audit(self):
        w = self.w
        copy = pls.new_version(self.price_list, w.employee, valid_from=TODAY + timedelta(days=1))
        copy.lines.filter(item=w.cement).update(unit_price=D('550'))
        copy.lines.filter(item=w.sand).delete()
        data = self.preview('price-list-audit', **PERIOD)
        self.assertEqual(len(self.section(data, 'Versions')['rows']), 2)
        changes = [r for r in self.section(data, 'Price changes against the previous version')['rows']
                   if '__kind__' not in r]
        repriced = next(r for r in changes if r['change'] == 'Re-priced')
        self.assertEqual((repriced['item_name'], repriced['old_price'], repriced['new_price'], repriced['change_pct']),
                         ('Cement', 500.0, 550.0, 10.0))
        self.assertIn('Removed', [r['change'] for r in changes])
        just_one = self.preview('price-list-audit', price_list=str(copy.pk), **PERIOD)
        self.assertEqual(len(self.section(just_one, 'Versions')['rows']), 2)       # every version of that code
        self.assertEqual(self.preview('price-list-audit', 400, price_list=str(w.company.pk))['error'],
                         'Price list not found for the selected company.')

    def test_filters_narrow_every_report(self):
        self.book()
        w = self.w
        mine = {'customer': str(self.customer.pk)}
        other = Customer.objects.create(company=w.company, customer_name='Other Co')
        theirs = {'customer': str(other.pk)}
        person = {'salesperson': w.employee.employee_id}
        for slug, header, params in (
                ('open-orders', 'Open lines', {**mine, 'warehouse': str(w.warehouse.pk)}),
                ('delivery-register', 'Deliveries', {**mine, 'warehouse': str(w.warehouse.pk), **PERIOD}),
                ('note-register', 'Notes', {**mine, 'note_status': 'POSTED', **PERIOD}),
                ('sales-register', 'Register', {**mine, 'project': '', **PERIOD})):
            self.assertTrue(self.section(self.preview(slug, **params), header)['rows'], slug)
            if slug != 'sales-register':
                self.assertEqual(self.section(self.preview(slug, **{**params, **theirs}), header)['rows'], [], slug)
        self.assertEqual(self.section(self.preview('open-orders', **person), 'Open lines')['rows'], [])
        self.customer.salesperson = w.employee
        self.customer.save(update_fields=['salesperson'])
        self.assertEqual(len(self.section(self.preview('open-orders', **person), 'Open lines')['rows']), 2)
        self.approved_quotation()
        self.assertEqual(self.cards(self.preview('quotation-conversion', **mine, **person, **PERIOD))['Quotations'],
                         '1')
        self.assertEqual(self.cards(self.preview('quotation-conversion', **theirs, **PERIOD))['Quotations'], '0')
        vat = self.preview('output-vat-register', **mine, **PERIOD)
        self.assertFalse([s for s in vat['sections'] if s.get('header') == 'Tie-out to the general ledger'])

    def test_empty_book_renders_every_report(self):
        for slug in REPORT_VIEWSETS:
            data = self.preview(slug, **PERIOD)
            self.assertTrue(data['sections'], slug)

    def test_pdf_and_excel_for_every_report(self):
        self.book()
        for slug in REPORT_VIEWSETS:
            for fmt in ('pdf', 'excel'):
                response = self.client.get(f'/api/sales/reports/{slug}/{fmt}/',
                                           {'company_id': str(self.w.company.pk), **PERIOD})
                self.assertEqual(response.status_code, 200, f'{slug} {fmt}: {response.content[:300]}')

    def test_errors_and_permissions(self):
        self.assertEqual(self.client.get('/api/sales/reports/sales-register/preview/').json()['error'],
                         'company_id is required.')
        self.assertEqual(self.preview('ar-ageing', 400, customer=str(self.w.company.pk))['error'],
                         'Customer not found for the selected company.')
        # an unknown enum value 400s rather than silently matching nothing
        for slug, key in (('sales-register', 'document_kind'), ('delivery-register', 'delivery_status'),
                          ('note-register', 'note_status')):
            self.assertIn(f"'{key}' must be one of", self.preview(slug, 400, **{key: 'BOGUS'})['error'])
        self.check_permission.return_value = False
        self.assertEqual(self.client.get('/api/sales/reports/catalogue/list/').status_code, 403)


class CatalogueTests(APIMixin, ReportBookBase):

    def test_every_catalogued_report_is_routed_and_its_filters_exist(self):
        self.assertEqual({r['slug'] for r in REPORTS}, set(REPORT_VIEWSETS))
        for report in REPORTS:
            self.assertTrue(set(report['filters']) <= set(FILTER_DEFINITIONS), report['slug'])
        data = self.client.get('/api/sales/reports/catalogue/list/').json()
        self.assertEqual(data['report_count'], len(REPORTS))
        self.assertEqual([g['key'] for g in data['groups']], ['pipeline', 'orders', 'billing', 'receivables', 'intercompany'])

    def test_utils_and_lookups(self):
        utils = self.client.get('/api/sales/reports/catalogue/utils/').json()
        self.assertIn({'id': 'region', 'name': 'Region'}, utils['group_by_options'])
        self.assertIn({'id': 'credit_note', 'name': 'Credit note'}, utils['document_kinds'])
        company = {'company_id': str(self.w.company.pk)}
        customers = self.client.get('/api/sales/reports/lookups/customers/', {**company, 'search': 'roads'}).json()
        self.assertEqual(customers['results'][0]['label'], 'Roads Dept (SLS-CUS-0001)')
        lists = self.client.get('/api/sales/reports/lookups/price-lists/', company).json()
        self.assertEqual(len(lists['results']), 1)
        self.assertEqual(self.client.get('/api/sales/reports/lookups/customer-groups/', company).json()['results'], [])
        for path in ('projects', 'warehouses', 'employees', 'item-categories', 'items-hierarchical'):
            self.assertEqual(self.client.get(f'/api/sales/reports/lookups/{path}/', company).status_code, 200, path)
        self.assertEqual(self.client.get('/api/sales/reports/lookups/customers/').status_code, 400)
