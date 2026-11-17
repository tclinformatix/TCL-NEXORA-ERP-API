"""Phase 4b: AR ageing, statement and dunning (O-10, O-11); revenue R-01…R-06; F-5 (withholding off the ledger)."""
from datetime import date, timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import FiscalPeriod, FiscalYear, JournalEntry
from customer_management.utils.customer_ledger import ledger_balance
from customer_management.utils.customer_overview import customer_overview
from sales.receivables.models import DunningLog, WithholdingCertificate
from sales.receivables.utils import ar_open_items as aro
from sales.receivables.utils import settlement_service as ss
from sales.revenue.models import DeferredRevenueSchedule, RevenueRun, RunStatus, RunType, ScheduleStatus
from sales.revenue.utils import accrual_service, deferred_service as dfs, margin, revenue_ledger, run_service
from sales.sales_invoice.models import SalesInvoice
from sales.sales_invoice.utils import invoice_service as inv
from sales.sales_order.models import SalesOrder, SalesOrderType

from tests.sales_management.base import D, TODAY, APIMixin, voucher_lines
from tests.sales_management.test_collections import CollectionsTestBase

YEAR = TODAY.year


def month_end(on):
    return dfs.month_end(on)


class RevenueTestBase(CollectionsTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Accrual reversals land on the first day of the next month, which may be next year.
        nxt = FiscalYear.objects.create(company=cls.w.company, start_date=date(YEAR + 1, 1, 1),
                                        end_date=date(YEAR + 1, 12, 31), is_active=False, is_closed=False)
        FiscalPeriod.objects.create(fiscal_year=nxt, name='Next', start_date=nxt.start_date,
                                    end_date=nxt.end_date, status='OPEN')

    def backdate(self, invoice, days_old, due_in):
        SalesInvoice.objects.filter(pk=invoice.pk).update(document_date=TODAY - timedelta(days=days_old),
                                                          due_date=TODAY + timedelta(days=due_in))
        return SalesInvoice.objects.get(pk=invoice.pk)

    def direct(self, lines, **data):
        data.setdefault('customer', self.customer)
        return inv.save_direct(SalesInvoice(company=self.w.company), {**data, 'lines': lines}, self.w.employee)

    def post_all(self):
        JournalEntry.objects.filter(company=self.w.company, status='SUBMITTED').update(status='POSTED')


class AgeingTests(RevenueTestBase):

    def test_buckets_credits_and_as_of(self):
        w = self.w
        old = self.backdate(self.invoice('4'), 60, -45)       # 2300, 45 days overdue
        new = self.backdate(self.invoice('2'), 0, 10)         # 1150, not yet due
        receipt = self.receipt('500', receipt_type='ADVANCE')
        data = aro.ageing(w.company)
        row = data['customers'][0]
        self.assertEqual((row['total_open'], row['overdue'], row['credits'], row['net']),
                         (D('3450'), D('2300'), D('500'), D('2950')))
        self.assertEqual((row['buckets']['d31_60'], row['buckets']['current'], row['oldest_overdue_days']),
                         (D('2300'), D('1150'), 45))
        self.assertEqual(data['totals']['net'], D('2950'))
        self.assertEqual(aro.ageing(w.company, customer=self.customer)['items'][0]['number'], old.invoice_no)

        ss.allocate(self.customer, self.item(old), receipt, D('500'), w.employee)
        self.assertEqual(aro.ageing(w.company)['customers'][0]['total_open'], D('2950'))
        # Yesterday: the new invoice did not exist, the match had not happened, the receipt not arrived.
        past = aro.ageing(w.company, TODAY - timedelta(days=1))
        self.assertEqual((past['customers'][0]['total_open'], past['customers'][0]['credits']), (D('2300'), D('0')))
        self.assertEqual(past['customers'][0]['buckets']['d31_60'], D('2300'))
        self.assertEqual(aro.bucket_of(0), 'current')
        self.assertEqual(aro.bucket_of(200), 'over_180')
        self.assertEqual(aro.bucket_of(75), 'd61_90')
        self.assertIn(new.invoice_no, [i['number'] for i in aro.ageing(w.company, customer=self.customer)['items']])

    def test_past_as_of_ignores_later_settlements_and_unallocations(self):
        w = self.w
        old = self.backdate(self.invoice('4'), 60, -45)
        receipt = self.receipt('2300')
        settlement = ss.allocate(self.customer, self.item(old), receipt, D('1000'), w.employee,
                                 on_date=TODAY - timedelta(days=5))
        self.assertEqual(aro.ageing(w.company, TODAY - timedelta(days=10))['customers'][0]['total_open'], D('2300'))
        self.assertEqual(aro.ageing(w.company, TODAY - timedelta(days=2))['customers'][0]['total_open'], D('1300'))
        ss.unallocate(settlement, w.employee, 'wrong')
        # Undone today: on a past date the match still stood; receipt credit as of then reflects it too.
        self.assertEqual(aro.ageing(w.company, TODAY - timedelta(days=2))['customers'][0]['total_open'], D('1300'))
        self.assertEqual(aro.ageing(w.company)['customers'][0]['total_open'], D('2300'))
        credits = aro.unapplied_credits(w.company, self.customer, TODAY - timedelta(days=1))
        self.assertEqual(credits, [])     # the receipt is dated today

    def test_past_as_of_counts_receipts_notes_and_ipcs(self):
        w = self.w
        receipt = self.receipt('800', receipt_type='ADVANCE')
        type(receipt).objects.filter(pk=receipt.pk).update(receipt_date=TODAY - timedelta(days=3))
        credits = aro.unapplied_credits(w.company, None, TODAY - timedelta(days=1))
        self.assertEqual([(c['kind'], c['free'], c['free_base']) for c in credits], [('receipt', D('800'), D('800'))])
        self.assertEqual(aro._ipc_paid_as_of(self.backdate(self.invoice('1'), 5, -1), TODAY), D('0'))

    def test_customer_360_section_and_document_ageing_widget(self):
        self.backdate(self.invoice('4'), 40, -35)
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(sections['ageing']['rows']['row']['buckets']['d31_60'], D('2300'))
        from analytics.finance.receivables import ArByPartyProvider
        provider = ArByPartyProvider.__new__(ArByPartyProvider)
        with patch.object(ArByPartyProvider, 'company_id', self.w.company.pk):
            block = provider._document_ageing(None)
        self.assertTrue(block['available'])
        self.assertEqual(block['overdue'], '2300.00')
        with patch.object(ArByPartyProvider, 'company_id', '00000000-0000-0000-0000-000000000000'):
            self.assertEqual(provider._document_ageing(None), {'available': False})


class StatementTests(RevenueTestBase):

    def test_statement_runs_the_customer_ledger(self):
        w = self.w
        first = self.invoice('4')
        second = self.invoice('2')
        start = TODAY - timedelta(days=1)
        data = aro.statement(self.customer, start, TODAY)
        self.assertEqual(data['opening'], D('0'))
        self.assertEqual([(r['type'], r['debit']) for r in data['rows']], [('Invoice', D('2300')), ('Invoice', D('1150'))])
        self.assertEqual(data['closing'], D('3450'))
        self.assertEqual(data['rows'][-1]['balance'], D('3450'))
        self.assertEqual(data['ageing']['row']['total_open'], D('3450'))
        self.assertEqual(data['company']['name'], w.company.company_name)
        # Opening balance carries everything before the window.
        later = aro.statement(self.customer, TODAY + timedelta(days=1), TODAY + timedelta(days=2))
        self.assertEqual((later['opening'], later['rows'], later['closing']), (D('3450'), [], D('3450')))
        with self.assertRaisesMessage(ValidationError, 'start date is after'):
            aro.statement(self.customer, TODAY, start)
        self.assertEqual({r['reference'] for r in data['rows']} >= set(), True)
        self.assertNotEqual(first.invoice_no, second.invoice_no)

    def test_withholding_certificate_is_a_credit_and_leaves_the_balance_f5(self):
        w = self.w
        invoice = self.invoice('4')
        before = ledger_balance(self.customer)
        cert = ss.save_certificate(WithholdingCertificate(company=w.company), {
            'customer': self.customer, 'certificate_type': 'VDS', 'certificate_no': 'M66-1', 'certificate_date': TODAY,
            'amount': D('300'), 'allocations': [{'kind': 'invoice', 'id': invoice.pk, 'amount': '300'}]}, w.employee)
        ss.post_certificate(cert, w.employee)
        self.assertEqual(ledger_balance(self.customer), before - D('300'))
        data = aro.statement(self.customer, TODAY, TODAY)
        self.assertEqual((data['rows'][-1]['credit'], data['rows'][-1]['type']), (D('300'), 'VDS / AIT certificate'))
        self.assertEqual(data['closing'], D('2000'))
        self.assertEqual(data['ageing']['row']['total_open'], D('2000'))
        from customer_management.utils.customer_ledger import balances_by_customer
        self.assertEqual(balances_by_customer(w.company)[str(self.customer.pk)], D('2000'))

    def test_matching_an_advance_nets_out_of_the_statement(self):
        w = self.w
        invoice = self.invoice('4')
        receipt = self.receipt('1000', receipt_type='ADVANCE')
        ss.allocate(self.customer, self.item(invoice), receipt, D('1000'), w.employee)
        data = aro.statement(self.customer, TODAY, TODAY)
        # The reclass Dr advance / Cr AR stays within the customer's own accounts: no row.
        self.assertEqual([r['type'] for r in data['rows']], ['Invoice'])


class DunningTests(RevenueTestBase):

    def test_levels_log_and_letter(self):
        w = self.w
        old = self.backdate(self.invoice('4'), 60, -45)
        self.backdate(self.invoice('1'), 0, 5)
        data = aro.dunning_list(w.company)
        row = data['customers'][0]
        self.assertEqual((row['overdue'], row['suggested_level'], row['last_reminder']), (D('2300'), 2, None))
        log = aro.log_reminder(self.customer, 2, w.employee, note='Please pay')
        self.assertEqual((log.overdue_amount, len(log.items), log.items[0]['number']), (D('2300'), 1, old.invoice_no))
        row = aro.dunning_list(w.company)['customers'][0]
        self.assertEqual((row['suggested_level'], row['last_reminder']['level']), (3, 2))
        letter = aro.dunning_dict(log)
        self.assertEqual((letter['level_display'], letter['note'], letter['customer']['name']),
                         ('Second reminder', 'Please pay', self.customer.customer_name))
        self.assertEqual(aro.level_for(10), 1)
        self.assertEqual(aro.level_for(90), 3)
        with self.assertRaisesMessage(ValidationError, 'level 1, 2 or 3'):
            aro.log_reminder(self.customer, 7, w.employee)
        with self.assertRaisesMessage(ValidationError, 'nothing overdue'):
            aro.log_reminder(self.customer, 1, w.employee, TODAY - timedelta(days=100))

    def test_customers_with_nothing_overdue_are_not_listed(self):
        self.backdate(self.invoice('1'), 0, 5)
        self.assertEqual(aro.dunning_list(self.w.company)['customers'], [])


class DeferredRevenueTests(RevenueTestBase):
    START, END = date(YEAR, 1, 1), date(YEAR, 3, 31)

    def deferred_invoice(self):
        invoice = self.direct([{'item': self.w.pumping, 'quantity': D('3')}])
        line = invoice.lines.get()
        dfs.set_service_periods(invoice, [{'id': line.pk, 'service_start': self.START.isoformat(),
                                           'service_end': self.END.isoformat()}], self.w.employee)
        return self.post(invoice)

    def test_month_slices_split_by_days(self):
        slices = dfs.month_slices(date(YEAR, 1, 16), date(YEAR, 2, 14), D('300'))
        self.assertEqual([(a.month, b.day, amount) for a, b, amount in slices],
                         [(1, 31, D('160.000')), (2, 14, D('140.000'))])
        uneven = dfs.month_slices(date(YEAR, 1, 1), date(YEAR, 1, 3), D('1'))
        self.assertEqual(sum(a for *_, a in uneven), D('1'))

    def test_invoice_defers_then_runs_release_month_by_month(self):
        w = self.w
        invoice = self.deferred_invoice()
        self.assertEqual(voucher_lines(invoice.journal_entry), {
            w.ar.code: (D('690'), D('0')), w.deferred.code: (D('0'), D('600')), w.output_vat.code: (D('0'), D('90'))})
        schedule = DeferredRevenueSchedule.objects.get(invoice=invoice)
        self.assertEqual((schedule.total_amount, schedule.lines.count(), schedule.revenue_account),
                         (D('600'), 3, w.service_revenue))
        self.assertEqual(sum(l.amount for l in schedule.lines.all()), D('600'))
        jan, feb, mar = schedule.lines.all()

        feb_end = month_end(date(YEAR, 2, 1))
        preview = run_service.preview(w.company, RunType.DEFERRED_RELEASE, feb_end)
        self.assertEqual((len(preview['lines']), preview['total']), (2, jan.amount + feb.amount))
        run = run_service.post_run(w.company, RunType.DEFERRED_RELEASE, feb_end, w.employee)
        self.assertTrue(run.run_no.startswith('SLS-RR-'))
        self.assertEqual((run.journal_entry.system_source, run.journal_entry.date), ('DEFERRED_REVENUE', feb_end))
        self.assertBalanced(run.journal_entry)
        self.assertEqual(voucher_lines(run.journal_entry), {
            w.deferred.code: (jan.amount + feb.amount, D('0')), w.service_revenue.code: (D('0'), jan.amount + feb.amount)})
        schedule.refresh_from_db()
        self.assertEqual((schedule.released_amount, schedule.status), (jan.amount + feb.amount, ScheduleStatus.ACTIVE))
        with self.assertRaisesMessage(ValidationError, 'Reverse those revenue runs first'):
            inv.reverse_invoice(invoice, w.employee, 'wrong')

        last = run_service.post_run(w.company, RunType.DEFERRED_RELEASE, month_end(date(YEAR, 3, 1)), w.employee)
        self.assertEqual(last.total_amount, mar.amount)
        schedule.refresh_from_db()
        self.assertEqual((schedule.released_amount, schedule.status), (D('600'), ScheduleStatus.COMPLETED))
        with self.assertRaisesMessage(ValidationError, 'No deferred revenue is due'):
            run_service.post_run(w.company, RunType.DEFERRED_RELEASE, month_end(date(YEAR, 4, 1)), w.employee)

        detail = run_service.run_dict(last, detail=True)
        self.assertEqual((detail['lines'][0]['invoice_no'], detail['lines'][0]['amount']), (invoice.invoice_no, mar.amount))
        last = run_service.reverse_run(last, w.employee, 'early')
        self.assertEqual(last.status, RunStatus.REVERSED)
        schedule.refresh_from_db()
        self.assertEqual((schedule.status, schedule.released_amount), (ScheduleStatus.ACTIVE, jan.amount + feb.amount))
        mar.refresh_from_db()
        self.assertIsNone(mar.run)
        run_service.reverse_run(run, w.employee, 'early')
        invoice = inv.reverse_invoice(invoice, w.employee, 'wrong customer')
        schedule.refresh_from_db()
        self.assertEqual(schedule.status, ScheduleStatus.CANCELLED)
        self.assertEqual(dfs.due_lines(w.company, month_end(date(YEAR, 12, 1))).count(), 0)
        for call, message in ((lambda: run_service.reverse_run(run, w.employee, 'x'), 'Only a posted'),
                              (lambda: run_service.preview(w.company, 'X', feb_end), 'deferred release or an accrual'),
                              (lambda: run_service.post_run(w.company, 'X', feb_end, w.employee), 'deferred release'),
                              (lambda: run_service.preview(w.company, RunType.ACCRUAL, date(YEAR, 2, 3)),
                               'last day of a month')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                call()

    def test_service_period_validation_and_customer_section(self):
        w = self.w
        invoice = self.direct([{'item': w.pumping, 'quantity': D('1')}])
        line = invoice.lines.get()
        for row, message in (({'id': line.pk, 'service_start': '2026-01-01'}, 'both the start and the end'),
                             ({'id': line.pk, 'service_start': '2026-02-01', 'service_end': '2026-01-01'},
                              'ends before it starts'),
                             ({'id': 'nope'}, 'does not belong')):
            with self.subTest(message), self.assertRaisesMessage(ValidationError, message):
                dfs.set_service_periods(invoice, [row], w.employee)
        dfs.set_service_periods(invoice, [{'id': line.pk, 'service_start': None, 'service_end': ''}], w.employee)
        line.refresh_from_db()
        self.assertFalse(line.is_deferred)
        self.deferred_invoice()
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(sections['deferred_revenue']['rows'][0]['total_amount'], D('600'))
        posted = SalesInvoice.objects.filter(status='POSTED').first()
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            dfs.set_service_periods(posted, [], w.employee)


class AccrualTests(RevenueTestBase):

    def setUp(self):
        super().setUp()
        self.order = self.open_order('10')
        billed = self.deliver(self.order, '4')
        self.post(inv.create_from_deliveries([billed], self.w.employee))
        self.deliver(self.order, '3')

    def test_delivered_not_invoiced_by_order_line(self):
        rows = accrual_service.delivered_not_invoiced(self.w.company)
        self.assertEqual([(r['quantity'], r['delivered'], r['invoiced'], r['amount']) for r in rows],
                         [(D('3'), D('7'), D('4'), D('1500.000'))])
        self.assertEqual(accrual_service.dni_dict(rows[0])['unit_price'], D('500.000000'))
        self.assertEqual(accrual_service.delivered_not_invoiced(self.w.company, TODAY - timedelta(days=1)), [])
        self.assertEqual(len(accrual_service.delivered_not_invoiced(self.w.company, customer=self.customer)), 1)
        SalesOrder.objects.filter(pk=self.order.pk).update(order_type=SalesOrderType.INTERNAL_PROJECT)
        self.assertEqual(accrual_service.delivered_not_invoiced(self.w.company), [])

    def test_accrual_run_posts_and_reverses_next_day(self):
        w = self.w
        end = month_end(TODAY)
        self.assertEqual(run_service.preview(w.company, RunType.ACCRUAL, end)['total'], D('1500.000'))
        run = run_service.post_run(w.company, RunType.ACCRUAL, end, w.employee, 'month end')
        self.assertEqual((run.journal_entry.system_source, run.journal_entry.date), ('REVENUE_ACCRUAL', end))
        self.assertEqual(voucher_lines(run.journal_entry), {w.accrued.code: (D('1500'), D('0')),
                                                           w.revenue.code: (D('0'), D('1500'))})
        back = run.auto_reversal
        self.assertEqual((back.run_type, back.posting_date, back.journal_entry.date),
                         (RunType.ACCRUAL_REVERSAL, end + timedelta(days=1), end + timedelta(days=1)))
        self.assertEqual(voucher_lines(back.journal_entry), {w.accrued.code: (D('0'), D('1500')),
                                                            w.revenue.code: (D('1500'), D('0'))})
        self.assertEqual(run_service.run_dict(back, detail=True)['lines'][0]['quantity'], D('3'))
        self.assertEqual(run_service.run_dict(run)['auto_reversal_no'], back.run_no)
        with self.assertRaisesMessage(ValidationError, 'already accrued'):
            run_service.post_run(w.company, RunType.ACCRUAL, end, w.employee)
        with self.assertRaisesMessage(ValidationError, 'automatic reversal'):
            run_service.reverse_run(back, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'reason'):
            run_service.reverse_run(run, w.employee, ' ')
        run_service.reverse_run(run, w.employee, 'wrong prices')
        self.assertEqual(set(RevenueRun.objects.values_list('status', flat=True)), {RunStatus.REVERSED})
        run_service.post_run(w.company, RunType.ACCRUAL, end, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Nothing was delivered'):
            run_service.post_run(w.company, RunType.ACCRUAL, month_end(TODAY - timedelta(days=40)), w.employee)


class LedgerMarginTests(RevenueTestBase):

    def test_revenue_ledger_reads_revenue_lines(self):
        w = self.w
        invoice = self.invoice('4')
        self.assertEqual(revenue_ledger.query(w.company, TODAY, TODAY), [])     # still with Finance
        rows = revenue_ledger.query(w.company, TODAY, TODAY, include_unposted=True)
        self.assertEqual([(r['source'], r['amount'], r['customer_name']) for r in rows],
                         [('SALES_INVOICE', D('2000'), self.customer.customer_name)])
        self.post_all()
        rows = revenue_ledger.query(w.company, TODAY, TODAY)
        self.assertEqual(len(rows), 1)
        for group in revenue_ledger.GROUPS:
            with self.subTest(group):
                self.assertEqual(revenue_ledger.summarise(rows, group)[0]['amount'], D('2000'))
        self.assertEqual(revenue_ledger.summarise(rows, 'customer')[0]['label'], self.customer.customer_name)
        self.assertEqual(revenue_ledger.query(w.company, TODAY, TODAY, source='MANUAL'), [])
        self.assertEqual(len(revenue_ledger.query(w.company, TODAY, TODAY, source='SALES_INVOICE',
                                                  account=w.revenue.pk, cost_center=w.cost_center.pk,
                                                  customer=self.customer, search=invoice.invoice_no[-4:])), 1)
        from customer_management.models import Customer
        stranger = Customer.objects.create(company=w.company, customer_name='Nobody')
        self.assertEqual(revenue_ledger.query(w.company, TODAY, TODAY, customer=stranger), [])
        self.assertEqual(revenue_ledger.source_label('IPC'), 'Construction IPC')
        self.assertEqual(revenue_ledger.source_label('SOMETHING_ELSE'), 'Something Else')

    def test_invoice_margin_and_profit_center_pnl(self):
        w = self.w
        invoice = self.invoice('4')
        d_line = invoice.lines.get().delivery_line
        data = margin.invoice_margin(invoice)
        self.assertEqual((data['revenue'], data['cost'], data['lines'][0]['cost_basis']),
                         (D('2000'), d_line.total_cost, 'delivery'))
        self.assertEqual(data['margin'], D('2000') - d_line.total_cost)
        service = margin.invoice_margin(self.post(self.direct([{'item': w.pumping, 'quantity': D('1')}])))
        self.assertEqual((service['cost'], service['lines'][0]['cost_basis'], service['margin_percent']),
                         (D('0'), 'none', D('100.00')))
        self.assertIsNone(margin._pct(D('1'), D('0')))

        # A supply to an own project from the same warehouse: memo value only.
        internal = self.open_order('2')
        delivery = self.deliver(internal, '2')
        SalesOrder.objects.filter(pk=internal.pk).update(order_type=SalesOrderType.INTERNAL_PROJECT)
        delivery.lines.update(memo_transfer_value=D('1100'))
        pnl = margin.profit_center_pnl(w.company, TODAY, TODAY, include_unposted=True)
        row = next(r for r in pnl['rows'] if r['cost_center_id'] == str(w.cost_center.pk))
        self.assertEqual((row['revenue'], row['internal_transfers']), (D('2200'), D('1100')))
        self.assertEqual(row['notional_profit'], row['revenue'] + row['internal_transfers'] - row['expense'])
        self.assertGreater(row['expense'], D('0'))
        self.assertEqual(pnl['totals']['revenue'], D('2200'))


class ReceivablesRevenueAPITests(APIMixin, RevenueTestBase):
    RC = '/api/sales/receivables/'
    RV = '/api/sales/revenue/'
    INV = '/api/sales/invoices/'

    def test_receivables_endpoints(self):
        w = self.w
        self.backdate(self.invoice('4'), 60, -45)
        r = self.client.get(f'{self.RC}ageing/', {'company': w.company.pk})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['data']['totals']['overdue'], D('2300'))
        r = self.client.get(f'{self.RC}ageing/', {'customer': self.customer.pk, 'as_of': TODAY.isoformat()})
        self.assertEqual(len(r.data['data']['items']), 1)
        r = self.client.get(f'{self.RC}statement/', {'customer': self.customer.pk})
        self.assertEqual((r.status_code, r.data['data']['closing']), (200, D('2300')))
        r = self.client.get(f'{self.RC}dunning/', {'company': w.company.pk})
        self.assertEqual(r.data['data']['customers'][0]['suggested_level'], 2)
        r = self.client.post(f'{self.RC}dunning/log/', {'customer': self.customer.pk, 'level': 2, 'note': 'x'},
                             format='json')
        self.assertEqual(r.status_code, 201, r.data)
        log_id = r.data['data']['id']
        self.assertEqual(self.client.get(f'{self.RC}dunning/{log_id}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.RC}get-model-history/').status_code, 200)
        r = self.client.get(f'{self.RC}dunning/{log_id}/letter/')
        self.assertEqual(r.data['data']['items'][0]['bucket'], 'd31_60')
        r = self.client.get(f'{self.RC}dunning-history/', {'company': w.company.pk, 'customer': self.customer.pk})
        self.assertEqual(r.data['pagination']['total_count'], 1)
        for path, params in (('ageing/', {'company': 'x'}), ('statement/', {'customer': 'x'}),
                             ('dunning/', {}), ('dunning/x/letter/', {})):
            self.assertIn(self.client.get(f'{self.RC}{path}', params).status_code, (400, 404), path)
        self.assertEqual(self.client.post(f'{self.RC}dunning/log/', {'customer': 'x'}, format='json').status_code, 400)
        with patch('sales.receivables.views.DunningLog.objects') as manager:
            manager.filter.side_effect = RuntimeError('db')
            self.assertEqual(self.client.get(f'{self.RC}dunning-history/').status_code, 400)
        self.assertEqual(DunningLog.objects.count(), 1)

    def test_revenue_endpoints(self):
        w = self.w
        invoice = self.direct([{'item': w.pumping, 'quantity': D('3')}])
        line = invoice.lines.get()
        r = self.client.put(f'{self.INV}{invoice.pk}/service-periods/', {'lines': [
            {'id': str(line.pk), 'service_start': f'{YEAR}-01-01', 'service_end': f'{YEAR}-03-31'}]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['data']['lines'][0]['service_end'], f'{YEAR}-03-31')
        invoice = self.post(invoice)
        r = self.client.get(f'{self.RV}lookups/', {'company': w.company.pk})
        self.assertTrue(r.data['data']['deferred_ready'] and r.data['data']['accrual_ready'])
        r = self.client.get(f'{self.RV}schedules/', {'company': w.company.pk, 'status': 'ACTIVE',
                                                     'customer': self.customer.pk, 'search': invoice.invoice_no})
        self.assertEqual(r.data['pagination']['total_count'], 1)
        schedule_id = r.data['results'][0]['id']
        self.assertEqual(self.client.get(f'{self.RV}schedules/{schedule_id}/').data['data']['total_amount'], D('600'))
        end = month_end(date(YEAR, 1, 1)).isoformat()
        r = self.client.get(f'{self.RV}runs/preview/', {'company': w.company.pk, 'run_type': 'DEFERRED_RELEASE',
                                                        'period_end': end})
        self.assertEqual(len(r.data['data']['lines']), 1)
        r = self.client.post(f'{self.RV}runs/post/', {'company': w.company.pk, 'run_type': 'DEFERRED_RELEASE',
                                                      'period_end': end}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        run_id = r.data['data']['id']
        r = self.client.get(f'{self.RV}runs/', {'company': w.company.pk, 'run_type': 'DEFERRED_RELEASE',
                                                'status': 'POSTED'})
        self.assertEqual(r.data['pagination']['total_count'], 1)
        self.assertEqual(self.client.get(f'{self.RV}runs/{run_id}/detail/').data['data']['run_no'],
                         RevenueRun.objects.get().run_no)
        r = self.client.post(f'{self.RV}runs/{run_id}/reverse/', {'reason': 'test'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'REVERSED'))
        self.assertEqual(self.client.get(f'{self.RV}runs/{run_id}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.RV}get-model-history/').status_code, 200)
        self.invoice('1')       # the release above was voided with its run; this puts revenue on the ledger
        r = self.client.get(f'{self.RV}ledger/', {'company': w.company.pk, 'date_from': f'{YEAR}-01-01',
                                                  'date_to': f'{YEAR}-12-31', 'include_unposted': '1',
                                                  'group_by': 'customer', 'customer': self.customer.pk})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data['group_by'], r.data['summary'][0]['label']), ('customer', self.customer.customer_name))
        r = self.client.get(f'{self.RV}delivered-not-invoiced/', {'company': w.company.pk,
                                                                  'customer': self.customer.pk})
        self.assertEqual(r.data['data']['rows'], [])
        r = self.client.get(f'{self.RV}invoice-margin/', {'invoice': invoice.pk})
        self.assertEqual(r.data['data']['revenue'], D('600'))
        r = self.client.get(f'{self.RV}profit-centers/', {'company': w.company.pk, 'include_unposted': 'true'})
        self.assertEqual(r.status_code, 200)
        for method, path, body in (('get', 'ledger/', {'company': 'x'}), ('get', 'lookups/', {'company': 'x'}),
                                   ('get', 'schedules/x/', {}), ('get', 'delivered-not-invoiced/', {}),
                                   ('get', 'runs/preview/', {'company': w.company.pk, 'run_type': 'X',
                                                             'period_end': end}),
                                   ('post', 'runs/post/', {'company': w.company.pk}), ('get', 'runs/x/detail/', {}),
                                   ('post', 'runs/x/reverse/', {}), ('get', 'invoice-margin/', {'invoice': 'x'}),
                                   ('get', 'profit-centers/', {})):
            response = getattr(self.client, method)(f'{self.RV}{path}', body)
            self.assertIn(response.status_code, (400, 404), path)
        for name in ('schedules', 'runs'):
            with patch(f'sales.revenue.views.{"DeferredRevenueSchedule" if name == "schedules" else "RevenueRun"}'
                       '.objects') as manager:
                manager.filter.side_effect = RuntimeError('db')
                self.assertEqual(self.client.get(f'{self.RV}{name}/').status_code, 400)

    def test_permission_gates(self):
        self.check_permission.return_value = False
        for method, path in (('get', f'{self.RC}ageing/'), ('get', f'{self.RC}statement/'),
                             ('post', f'{self.RC}dunning/log/'), ('get', f'{self.RV}ledger/'),
                             ('post', f'{self.RV}runs/post/'), ('post', f'{self.RV}runs/x/reverse/'),
                             ('put', f'{self.INV}x/service-periods/'), ('get', f'{self.RC}dunning/x/get-history/'),
                             ('get', f'{self.RC}get-model-history/'), ('get', f'{self.RV}runs/x/get-history/'),
                             ('get', f'{self.RV}get-model-history/')):
            self.assertEqual(getattr(self.client, method)(path).status_code, 403, path)
