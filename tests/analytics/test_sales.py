"""The Sales tab (X-03a): every widget agrees with the report behind it."""
from datetime import timedelta
from unittest import mock

from rest_framework.test import APIRequestFactory

from analytics.core.context import ERPAnalyticsContext
from analytics.sales.service import SalesAgeing, SalesSeries, SalesSummary, SalesTopCustomers, _series_of
from analytics.sales.views import SalesAnalyticsViewSet
from tests.sales_management.base import TODAY
from tests.sales_management.test_sales_reports import ReportBookBase

START = TODAY - timedelta(days=29)


class SalesTabTests(ReportBookBase):

    def context(self, **fields):
        company = str(self.w.company.pk)
        return ERPAnalyticsContext(**{'request': None, 'user': None, 'company_ids': (company,), 'company_id': company, 'date_from': START,
                                      'date_to': TODAY, 'as_of': TODAY, 'is_superuser': True, **fields})

    def data(self, provider, **fields):
        return provider(self.context(**fields)).build()['data']

    def test_summary_matches_the_reports(self):
        self.book()
        data = self.data(SalesSummary)
        self.assertEqual(
            {k: data[k] for k in ('net_sales', 'credited', 'billed', 'invoices', 'backlog_value', 'open_orders',
                                  'dni_value', 'receivable_open', 'receivable_overdue', 'dso_days')},
            {'net_sales': '1000.00', 'credited': '1000.00', 'billed': '1150.00', 'invoices': 1,
             'backlog_value': '6500.00', 'open_orders': 2, 'dni_value': '1500.00', 'receivable_open': '650.00',
             'receivable_overdue': '0.00', 'dso_days': '17.0'})
        self.assertEqual((data['date_from'], data['needs_company']), (START.isoformat(), False))

    def test_series_customers_and_ageing(self):
        self.book()
        series = self.data(SalesSeries)['buckets']
        self.assertEqual(series[-1], {'month': TODAY.replace(day=1).isoformat(), 'sales': '1000.00',
                                      'construction': '0.00', 'other': '0.00', 'total': '1000.00'})
        # an empty month is a zero bucket, not a gap in the axis
        self.assertEqual(series[0]['month'], START.replace(day=1).isoformat())
        wide = self.data(SalesSeries, date_from=TODAY.replace(day=1) - timedelta(days=70))['buckets']
        self.assertEqual(len(wide), 4)
        self.assertEqual([b['total'] for b in wide[:3]], ['0.00'] * 3)
        self.assertEqual([_series_of(s) for s in ('SALES_INVOICE', 'IPC', 'MANUAL')],
                         ['sales', 'construction', 'other'])
        customers = self.data(SalesTopCustomers)
        self.assertEqual(customers['customers'], [{
            'customer_id': str(self.customer.pk), 'customer_name': 'Roads Dept', 'net_sales': '1000.00',
            'share': '100.00', 'open': '650.00', 'overdue': '0.00'}])
        ageing = self.data(SalesAgeing)
        self.assertEqual((ageing['total_open'], ageing['buckets'][0]['amount'], ageing['overdue_customers']),
                         ('650.00', '650.00', []))

    def test_scope_guards(self):
        empty = self.data(SalesSummary, company_ids=(), company_id=None)
        self.assertEqual((empty['has_scope'], empty['needs_company']), (False, False))
        several = self.data(SalesSummary, company_ids=(str(self.w.company.pk), 'other'), company_id=None)
        self.assertEqual((several['needs_company'], several['company_count']), (True, 2))
        gone = self.data(SalesAgeing, company_ids=('00000000-0000-0000-0000-000000000000',),
                         company_id='00000000-0000-0000-0000-000000000000')
        self.assertFalse(gone['has_scope'])
        quiet = self.data(SalesTopCustomers)
        self.assertEqual((quiet['customers'], quiet['net_sales']), ([], '0.00'))

    def test_view_caches_and_hides_failures(self):
        view = SalesAnalyticsViewSet()
        request = APIRequestFactory().get('/api/analytics/sales/summary/')

        def serve(key='sales.summary', context=None):
            with mock.patch.object(ERPAnalyticsContext, 'build', return_value=context or self.context()):
                return view._serve_provider(request, key, 'sales summary')

        # `refresh` skips the read but stores the answer, so the next call is a hit -- no cache flush needed.
        self.assertEqual(serve(context=self.context(refresh=True)).data['cache'], 'miss')
        self.assertEqual(serve().data['cache'], 'hit')
        denied = serve(context=self.context(is_superuser=False))
        self.assertEqual(denied.status_code, 403)
        with mock.patch.object(SalesSummary, 'build', side_effect=RuntimeError('SELECT secret')):
            failed = serve(context=self.context(refresh=True))
        self.assertEqual((failed.status_code, failed.data['code']), (500, 'ProviderError'))
        self.assertNotIn('secret', str(failed.data))
