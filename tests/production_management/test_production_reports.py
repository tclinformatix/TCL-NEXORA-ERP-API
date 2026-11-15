"""
Phase 6c: production reports (X-02), worked by hand on the reference order (standard 65.22 / m3, slurry 15).

The book (everything dated today):
    A  10 m3: cement 31 issued, batching 1.2 h L / 1.0 h M, mixing 10 m3, received 10 + slurry 1 → closed.
       actual 472 + 220 = 692, credited 667.20 → variance 24.80 (usage 4.80, conversion 20).
    B  10 m3: cement 30.6, batching 1.0 / 1.0, mixing 10, received 8 + slurry 0.8 → completed, not closed.
       standard for 8: cement 24.48 → usage 6.12 × 12 = 73.44; conversion 200 − 160 = 40 → 113.44 in WIP.
    C  10 m3 released: cement 10 issued (120), nothing else → 120 in WIP.

    Output at standard: 652.20 + 15 + 521.76 + 12 = 1,200.96 (main 1,173.96).
    Yield (A, B completed): planned 2 × 652.20 = 1,304.40, received 18 × 65.22 = 1,173.96 → 90.0 %.
    Cost per unit (A closed): 652.20 + 24.80 = 677.00 → 67.70 / m3 against 65.22.
    WIP: B 113.44 + C 120 = 233.44.
    Utilisation: the plant logged 1 + 1 machine hours (machine hours win over labour); the mixer logs output only.
"""
from datetime import date, timedelta

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry
from production.costing.utils import production_cost_service as costing
from production.production_order.utils import production_order_service as orders
from production.production_setup.serializers import WorkCenterWriteSerializer
from production.production_setup.utils.capacity import available_hours, working_days_in, working_days_label
from production.reports.base import rows as R
from production.reports.catalogue.registry import FILTER_DEFINITIONS, REPORTS
from production.reports.urls import REPORT_VIEWSETS

from tests.production_management.base import ExecutionTestBase
from tests.production_management.test_execution import ExecutionHelpers
from tests.production_management.test_overhead_true_up import TrueUpBase
from tests.sales_management.base import TODAY, D, APIMixin

START = TODAY - timedelta(days=29)
PERIOD = {'date_from': str(START), 'date_to': str(TODAY)}


class ProductionBookBase(ExecutionHelpers, ExecutionTestBase):

    def run_order(self, cement, receive, labour):
        w = self.w
        order = self.released_order()
        self.issue(order, cement, allow_excess=True)
        self.log(order, 10, labour_hours=labour, machine_hours='1.0')
        self.log(order, 20, output_quantity='10')
        self.receive(order, [(w.concrete, receive), (w.slurry, D(str(receive)) / 10)])
        return orders.complete(order, w.employee)

    def book(self):
        self.order_a, _ = costing.close(self.run_order(31, 10, '1.2'), self.w.employee)
        self.order_b = self.run_order('30.6', 8, '1.0')
        self.order_c = self.released_order()
        self.issue(self.order_c, 10)

    def post_vouchers(self):
        JournalEntry.objects.filter(company=self.w.company).update(status='POSTED')


class RowTests(ProductionBookBase):

    def test_output_yield_and_cost(self):
        self.book()
        w = self.w
        output = R.output_rows(w.company, START, TODAY)
        self.assertEqual(sum(r['value'] for r in output), D('1200.96'))
        self.assertEqual(sum(r['value'] for r in output if r['role_code'] == 'MAIN'), D('1173.96'))
        self.assertEqual(len(R.output_rows(w.company, START, TODAY, role='BY_PRODUCT')), 2)

        yields = R.yield_rows(w.company, START, TODAY)
        self.assertEqual([(r['order_no'], r['yield_percent'], r['by_product_received']) for r in yields],
                         [(self.order_a.order_no, D('100.0'), D('1.000')),
                          (self.order_b.order_no, D('80.0'), D('0.800'))])
        from production.reports.production_yield.utils import yield_summary
        s = yield_summary(yields)
        self.assertEqual((s['planned_value'], s['received_value'], s['value_yield_percent'], s['below_plan']),
                         (D('1304.40'), D('1173.96'), D('90.0'), 1))
        [by_item] = R.yield_by_item(yields)
        self.assertEqual((by_item['orders'], by_item['yield_percent']), (2, D('90.0')))

        [cost] = R.cost_rows(w.company, START, TODAY)
        self.assertEqual((cost['std_value'], cost['total_variance'], cost['actual_value'], cost['actual_unit_cost'],
                          cost['variance_per_unit'], cost['usage_variance'], cost['conversion_variance']),
                         (D('652.20'), D('24.80'), D('677.00'), D('67.70'), D('2.48'), D('4.80'), D('20.00')))
        months = R.summarise_costs([cost], 'month', R.period_months(START - timedelta(days=40), TODAY))
        self.assertEqual(months[-1]['total_variance'], D('24.80'))
        self.assertEqual(months[0]['orders'], 0)                     # empty months are kept as zero
        self.assertIsNone(months[-1]['actual_unit_cost'])            # no unit cost across a month of items
        self.assertEqual(R.summarise_costs([cost], 'item')[0]['actual_unit_cost'], D('67.70'))

    def test_consumption_against_the_bom(self):
        self.book()
        rows = R.consumption_rows(self.w.company, START, TODAY)
        self.assertEqual([(r['order_no'], r['component'], r['std_quantity'], r['issued_quantity'], r['usage_variance'])
                          for r in rows],
                         [(self.order_a.order_no, 'Cement', D('30.600'), D('31.000'), D('4.80')),
                          (self.order_a.order_no, 'Sand', D('5.000'), D('5.000'), D('0.00')),
                          (self.order_b.order_no, 'Cement', D('24.480'), D('30.600'), D('73.44')),
                          (self.order_b.order_no, 'Sand', D('4.000'), D('4.000'), D('0.00'))])
        cement = R.consumption_by_component(rows)[0]
        self.assertEqual((cement['label'], cement['orders'], cement['usage_variance'], cement['quantity_variance']),
                         ('Cement', 2, D('78.24'), D('6.520')))
        only_b = R.consumption_rows(self.w.company, START, TODAY, order=self.order_b)
        self.assertEqual({r['order_no'] for r in only_b}, {self.order_b.order_no})

    def test_wip_as_at_and_ledger(self):
        self.book()
        w = self.w
        rows = R.wip_rows(w.company, TODAY)
        self.assertEqual([(r['order_no'], r['material'], r['conversion'], r['output'], r['wip']) for r in rows],
                         [(self.order_b.order_no, D('447.20'), D('200.00'), D('533.76'), D('113.44')),
                          (self.order_c.order_no, D('120.00'), D('0.00'), D('0.00'), D('120.00'))])
        self.assertEqual(R.wip_rows(w.company, TODAY - timedelta(days=1)), [])   # nothing existed yesterday
        ledger = R.wip_ledger(w.company, TODAY)
        self.assertEqual(ledger['posted'] + ledger['pending'], D('233.44'))
        self.post_vouchers()
        self.assertEqual(R.wip_ledger(w.company, TODAY), {'account': w.wip, 'posted': D('233.44'),
                                                          'pending': D('0.00')})
        # a reopened order puts its cleared variance back into WIP
        costing.reopen(self.order_a, w.employee, 'Late hours')
        reopened = {r['order_no']: r['wip'] for r in R.wip_rows(w.company, TODAY)}
        self.assertEqual(reopened[self.order_a.order_no], D('24.80'))
        w.production_config.wip_account = None
        w.production_config.save()
        self.assertIsNone(R.wip_ledger(w.company, TODAY))

    def test_utilisation(self):
        self.book()
        w = self.w
        rows = {r['name']: r for r in R.utilisation_rows(w.company, START, TODAY)}
        plant, mixer = rows['RMC Plant 1'], rows['Mixer 1']
        days = sum(1 for i in range(30) if (START + timedelta(days=i)).weekday() != 4)
        self.assertEqual((plant['days'], plant['available_hours']), (days, D(8 * days).quantize(D('0.001'))))
        self.assertEqual((plant['machine_hours'], plant['labour_hours'], plant['used_hours']),
                         (D('2.000'), D('2.200'), D('2.000')))
        self.assertEqual(plant['utilisation_percent'], R.pct(2, 8 * days))
        self.assertEqual((mixer['used_hours'], mixer['output_quantity'], mixer['hours_from_output']),
                         (D('0.000'), D('20.000'), False))
        w.mixer.capacity_per_hour = D('5')
        w.mixer.working_days = [0, 1, 2, 3, 4, 5, 6]
        w.mixer.save()
        mixer = {r['name']: r for r in R.utilisation_rows(w.company, START, TODAY, work_center=w.mixer)}['Mixer 1']
        self.assertEqual((mixer['used_hours'], mixer['hours_from_output'], mixer['days'], mixer['working_days']),
                         (D('4.000'), True, 30, 'Every day'))


class CapacityTests(ExecutionTestBase):

    def test_working_days_and_labels(self):
        wc = self.w.plant_wc
        week = (date(2026, 11, 7), date(2026, 11, 13))                # Saturday → Friday
        self.assertEqual((wc.working_days, working_days_in(wc, *week)), ([0, 1, 2, 3, 5, 6], 6))
        self.assertEqual(available_hours(wc, *week), D('48'))
        self.assertEqual(working_days_in(wc, date(2026, 11, 13), date(2026, 11, 13)), 0)
        self.assertEqual(working_days_in(wc, week[1], week[0]), 0)
        wc.working_days = [4]
        self.assertEqual(working_days_in(wc, date(2026, 11, 1), date(2026, 11, 30)), 4)   # four Fridays
        self.assertEqual([working_days_label(d) for d in ([0, 1, 2, 3, 5, 6], [0, 1, 2, 3, 4], [2], [0, 2, 5],
                                                          list(range(7)))],
                         ['Sat–Thu', 'Mon–Fri', 'Wed', 'Sat, Mon, Wed', 'Every day'])

    def test_working_days_validation(self):
        w = self.w

        def validate(days):
            s = WorkCenterWriteSerializer(w.plant_wc, data={'working_days': days}, partial=True,
                                          context={'company': w.company})
            return s.is_valid(), s.errors.get('working_days'), s.validated_data.get('working_days') if s.is_valid() \
                else None

        self.assertEqual(validate([6, 0, 5]), (True, None, [0, 5, 6]))
        for bad, message in (([], 'Pick at least one'), ([7], 'weekday numbers'), ([True], 'weekday numbers'),
                             (['1'], 'weekday numbers'), ([1, 1], 'listed twice'), ('Mon', 'Pick at least one')):
            ok, errors, _ = validate(bad)
            self.assertFalse(ok, bad)
            self.assertIn(message, str(errors), bad)


class AbsorptionAndPlantTests(TrueUpBase):

    def test_absorption_rows_match_the_true_up(self):
        from production.reports.absorption.utils import absorption_rows, by_kind
        self.absorb()
        self.spend()
        rows, not_configured = absorption_rows(self.w.company, START, TODAY)
        self.assertEqual(not_configured, [])
        self.assertEqual([(r['kind'], r['actual_amount'], r['absorbed_amount'], r['variance'], r['position'])
                          for r in rows],
                         [('Labour', D('260.00'), D('200.00'), D('60.00'), 'Under-absorbed'),
                          ('Machine', D('40.00'), D('50.00'), D('-10.00'), 'Over-absorbed'),
                          ('Overhead', D('30.00'), D('30.00'), D('0.00'), 'Even')])
        # awaiting posting: the 60 payroll accrual and the log's own 200 absorption voucher (still SUBMITTED)
        self.assertEqual(rows[0]['pending_amount'], D('260.00'))
        self.assertEqual(sum(g['variance'] for g in by_kind(rows)), D('50.00'))

    def test_plant_pnl_is_the_plant_cost_centers_only(self):
        from tests.production_management.test_overhead_true_up import book
        w = self.w
        book(w, w.salary, 200)
        book(w, w.salary, 60, status='SUBMITTED')
        book(w, w.power, 999, cost_center=w.cost_center)             # not a plant: left out
        posted = R.plant_pnl(w.company, START, TODAY)
        self.assertEqual([(r['cost_center'], r['expense']) for r in posted['rows']],
                         [(w.plant_cost_center.cost_center_name, D('200'))])
        self.assertEqual(posted['totals']['notional_profit'], D('-200'))
        with_pending = R.plant_pnl(w.company, START, TODAY, include_unposted=True)
        self.assertEqual(with_pending['totals']['expense'], D('260'))


class ReportAPITests(APIMixin, ProductionBookBase):

    def preview(self, slug, status=200, **params):
        response = self.client.get(f'/api/production/reports/{slug}/preview/',
                                   {'company_id': str(self.w.company.pk), **params})
        self.assertEqual(response.status_code, status, response.content[:500])
        return response.json()

    @staticmethod
    def section(data, header):
        return next(s for s in data['sections'] if s.get('header') == header)

    @staticmethod
    def cards(data):
        cards = next(s for s in data['sections'] if s['kind'] == 'cards')
        return {c['label']: c['value'] for c in cards['items']}

    def test_reports_show_the_book(self):
        self.book()
        register = self.preview('production-order-register', **PERIOD)
        self.assertEqual(self.cards(register)['Orders'], '3')
        # A, B and C are live: 3 × 10 × 65.22. Before release there is no standard, and a cancelled order's is history.
        self.assertEqual(self.cards(register)['Standard Value (live)'], '1,956.600')
        self.new_order()                                             # a draft: no standard yet
        orders.cancel(self.released_order(), self.w.employee, 'not needed')
        rows = {r['status_code']: r for r in R.order_register_rows(self.w.company, START, TODAY)}
        self.assertEqual((rows['DRAFT']['std_value'], rows['DRAFT']['std_unit_cost'], rows['DRAFT']['yield_percent']),
                         (D('0'), None, None))
        self.assertEqual((rows['CANCELLED']['std_value'], rows['CANCELLED']['std_unit_cost']), (D('0'), D('65.22')))
        self.assertEqual(len(self.preview('production-order-register', order_status='CLOSED', **PERIOD)
                             ['sections'][3]['rows']), 1)
        self.assertEqual(self.cards(self.preview('production-output', **PERIOD))['Output at Standard'], '1,200.960')
        self.assertEqual(self.cards(self.preview('production-yield', **PERIOD))['Value Yield'], '90.0%')
        self.assertEqual(self.cards(self.preview('material-consumption', **PERIOD))['Usage Variance'], '78.240')
        cost = self.preview('cost-per-unit', group_by='item', **PERIOD)
        self.assertEqual(self.section(cost, 'By item')['rows'][0]['actual_unit_cost'], 67.7)
        self.assertEqual(self.cards(cost)['Total Variance'], '24.800')
        self.assertIn("'group_by' must be one of", self.preview('cost-per-unit', 400, group_by='colour')['error'])
        util = self.preview('work-center-utilisation', **PERIOD)
        self.assertEqual(self.cards(util)['Hours Used'], '2.000')

    def test_wip_tie_out_and_provisional(self):
        self.book()
        data = self.preview('wip-balance')
        tie = {r['label'][:30]: r['amount'] for r in self.section(data, 'Tie-out to the ledger')['rows']}
        self.assertEqual(self.cards(data)['WIP (documents)'], '233.440')
        provisional = self.preview('wip-balance', include_unposted='true')
        self.assertEqual(provisional['sections'][0]['header'], 'Provisional')
        self.assertEqual(self.cards(provisional)['Difference'], '0.000')
        self.post_vouchers()
        self.assertEqual(self.cards(self.preview('wip-balance'))['Difference'], '0.000')
        self.assertEqual(len(tie), 4)
        one = self.preview('wip-balance', item=str(self.w.concrete.pk))
        self.assertIn('clear the product filter', one['sections'][-1]['text'])

    def test_absorption_without_spend_accounts_is_a_note(self):
        self.book()
        data = self.preview('absorption-vs-actual', **PERIOD)
        self.assertIn('no spend accounts', self.section(data, 'Not compared')['text'])
        plant = self.preview('plant-pnl', **PERIOD)
        self.assertEqual(self.cards(plant)['Margin'], '—')

    def test_empty_book_renders_every_report(self):
        for slug in REPORT_VIEWSETS:
            data = self.preview(slug, **PERIOD)
            self.assertTrue(data['sections'], slug)

    def test_pdf_and_excel_for_every_report(self):
        self.book()
        for slug in REPORT_VIEWSETS:
            for kind in ('pdf', 'excel'):
                response = self.client.get(f'/api/production/reports/{slug}/{kind}/',
                                           {'company_id': str(self.w.company.pk), 'include_unposted': 'true',
                                            **PERIOD})
                self.assertEqual(response.status_code, 200, f'{slug} {kind}: {response.content[:300]}')

    def test_errors_and_permissions(self):
        self.assertIn('company_id is required', self.client.get(
            '/api/production/reports/production-yield/preview/').json()['error'])
        self.assertIn("'order_status' must be one of",
                      self.preview('production-order-register', 400, order_status='LOST')['error'])
        self.assertIn("'output_role' must be one of",
                      self.preview('production-output', 400, output_role='WASTE')['error'])
        self.assertIn("cannot be after", self.preview('production-yield', 400, date_from=str(TODAY),
                                                      date_to=str(START))['error'])
        bogus = '00000000-0000-0000-0000-000000000000'
        self.assertIn('Work center not found', self.preview('work-center-utilisation', 400, work_center=bogus)['error'])
        self.assertIn('Production order not found',
                      self.preview('material-consumption', 400, production_order=bogus)['error'])
        self.assertIn('Item not found', self.preview('cost-per-unit', 400, item=bogus)['error'])
        self.check_permission.return_value = False
        self.preview('production-yield', 403, **PERIOD)


class CatalogueTests(APIMixin, ProductionBookBase):

    def test_every_catalogued_report_is_routed_and_its_filters_exist(self):
        self.assertEqual({r['slug'] for r in REPORTS}, set(REPORT_VIEWSETS))
        for report in REPORTS:
            for name in report['filters']:
                self.assertIn(name, FILTER_DEFINITIONS, report['slug'])
        data = self.client.get('/api/production/reports/catalogue/list/').json()
        self.assertEqual(data['report_count'], len(REPORTS))

    def test_utils_and_lookups(self):
        self.book()
        utils = self.client.get('/api/production/reports/catalogue/utils/').json()
        self.assertEqual({o['id'] for o in utils['group_by_options']}, {'order', 'item', 'month'})
        self.assertIn('CLOSED', {o['id'] for o in utils['order_statuses']})
        company = str(self.w.company.pk)
        for path, expected in (('producible-items', 'Concrete'), ('work-centers', 'RMC Plant 1'),
                               ('production-orders', self.order_a.order_no), ('warehouses', None)):
            data = self.client.get(f'/api/production/reports/lookups/{path}/', {'company_id': company}).json()
            self.assertTrue(data['results'], path)
            if expected:
                self.assertTrue(any(expected in r['label'] for r in data['results']), (path, data))
        search = self.client.get('/api/production/reports/lookups/work-centers/',
                                 {'company_id': company, 'search': 'mixer'}).json()
        self.assertEqual([r['label'].split(' — ')[1] for r in search['results']], ['Mixer 1'])
        self.assertEqual(self.client.get('/api/production/reports/lookups/work-centers/').status_code, 400)


class ValidationGuardTests(ExecutionTestBase):

    def test_bad_choice_raises(self):
        from production.reports.base.report_context import ProductionReportContext
        with self.assertRaisesMessage(ValidationError, "'order_status' must be one of"):
            ProductionReportContext.choice_param({'order_status': 'X'}, 'order_status', ['A'])
        self.assertIsNone(ProductionReportContext.choice_param({}, 'order_status', ['A']))
