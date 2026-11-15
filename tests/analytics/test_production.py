"""The Production tab (X-03b): every widget agrees with the report behind it (book: test_production_reports)."""
from datetime import timedelta
from unittest import mock

from rest_framework.test import APIRequestFactory

from analytics.core.context import ERPAnalyticsContext
from analytics.production.service import (
    ProductionItems, ProductionSeries, ProductionSummary, ProductionWorkCenters,
)
from analytics.production.views import ProductionAnalyticsViewSet
from production.reports.base import rows as R
from tests.production_management.test_production_reports import START, ProductionBookBase
from tests.sales_management.base import TODAY


class ProductionTabTests(ProductionBookBase):

    def context(self, **fields):
        company = str(self.w.company.pk)
        return ERPAnalyticsContext(**{'request': None, 'user': None, 'company_ids': (company,), 'company_id': company,
                                      'date_from': START, 'date_to': TODAY, 'as_of': TODAY, 'is_superuser': True,
                                      **fields})

    def data(self, provider, **fields):
        return provider(self.context(**fields)).build()['data']

    def test_summary_matches_the_reports(self):
        self.book()
        data = self.data(ProductionSummary)
        days = R.utilisation_rows(self.w.company, START, TODAY)
        available = sum(r['available_hours'] for r in days)
        self.assertEqual(
            {k: data[k] for k in ('output_value', 'main_output_value', 'receipts', 'orders_completed', 'below_plan',
                                  'value_yield_percent', 'orders_closed', 'std_value', 'total_variance',
                                  'variance_percent', 'wip_value', 'wip_orders', 'used_hours', 'available_hours')},
            {'output_value': '1200.96', 'main_output_value': '1173.96', 'receipts': 2, 'orders_completed': 2,
             'below_plan': 1, 'value_yield_percent': '90.0', 'orders_closed': 1, 'std_value': '652.20',
             'total_variance': '24.80', 'variance_percent': '3.8', 'wip_value': '233.44', 'wip_orders': 2,
             'used_hours': '2.00', 'available_hours': f'{available:.2f}'})
        self.assertEqual(data['utilisation_percent'], str(R.pct(2, available)))

    def test_series_items_and_work_centers(self):
        self.book()
        series = self.data(ProductionSeries)['buckets']
        self.assertEqual(series[-1], {'month': TODAY.replace(day=1).isoformat(), 'output': '1200.96',
                                      'variance': '24.80'})
        self.assertEqual(series[0]['month'], START.replace(day=1).isoformat())
        wide = self.data(ProductionSeries, date_from=TODAY.replace(day=1) - timedelta(days=70))['buckets']
        self.assertEqual((len(wide), [b['output'] for b in wide[:3]]), (4, ['0.00'] * 3))
        items = self.data(ProductionItems)
        self.assertEqual(items['items'], [{
            'item_id': str(self.w.concrete.pk), 'item_name': self.w.concrete.name, 'uom': self.w.m3.symbol,
            'quantity': '18.000', 'output_value': '1173.96', 'share': '100.00', 'std_unit_cost': '65.22',
            'actual_unit_cost': '67.70', 'variance': '24.80', 'yield_percent': '90.0'}])
        centers = self.data(ProductionWorkCenters)
        self.assertEqual([c['name'] for c in centers['work_centers']], ['RMC Plant 1', 'Mixer 1'])
        self.assertEqual((centers['used_hours'], centers['work_center_count']), ('2.00', 2))

    def test_scope_guards(self):
        empty = self.data(ProductionSummary, company_ids=(), company_id=None)
        self.assertEqual((empty['has_scope'], empty['needs_company']), (False, False))
        self.assertIn('no production', empty['reason'])
        several = self.data(ProductionSummary, company_ids=(str(self.w.company.pk), 'other'), company_id=None)
        self.assertEqual((several['needs_company'], several['company_count']), (True, 2))
        self.assertIn('Production costs', several['reason'])
        quiet = self.data(ProductionItems)
        self.assertEqual((quiet['items'], quiet['output_value']), ([], '0.00'))
        none = self.data(ProductionSummary)
        self.assertEqual((none['value_yield_percent'], none['wip_value']), (None, '0.00'))

    def test_view_caches_and_hides_failures(self):
        view = ProductionAnalyticsViewSet()
        request = APIRequestFactory().get('/api/analytics/production/summary/')

        def serve(key='production.summary', context=None):
            with mock.patch.object(ERPAnalyticsContext, 'build', return_value=context or self.context()):
                return view._serve_provider(request, key, 'production summary')

        self.assertEqual(serve(context=self.context(refresh=True)).data['cache'], 'miss')
        self.assertEqual(serve().data['cache'], 'hit')
        self.assertEqual(serve(context=self.context(is_superuser=False)).status_code, 403)
        with mock.patch.object(ProductionSummary, 'build', side_effect=RuntimeError('secret detail')):
            failed = serve(context=self.context(refresh=True))
        self.assertEqual((failed.status_code, failed.data['code']), (500, 'ProviderError'))
        self.assertNotIn('secret', str(failed.data))
