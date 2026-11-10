"""Phase 5: production configuration (M-01), work centers and rates (M-02), routings (M-03)."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from production.bom.models import BOMStatus
from production.production_setup.models import ProductionAccountingConfig, Routing, WorkCenter
from production.production_setup.utils.production_accounts import ProductionAccounts
from production.production_setup.utils.routing_service import copy_routing, ensure_editable
from production.production_setup.utils.work_center_rates import rate_on

from tests.production_management.base import ProductionTestBase, make_bom
from tests.sales_management.base import D, TODAY, APIMixin, build_inventory, build_world


class RateAndRoutingTests(ProductionTestBase):

    def test_rate_on_picks_the_latest_started_rate(self):
        w = self.w
        self.assertEqual(rate_on(w.plant_wc).labour_rate, D('100'))
        self.assertEqual(rate_on(w.plant_wc, TODAY - timedelta(days=20)).labour_rate, D('80'))
        self.assertIsNone(rate_on(w.plant_wc, TODAY - timedelta(days=90)))
        self.assertEqual(rate_on(w.plant_wc).total_rate, D('180'))

    def test_codes_are_numbered_per_company(self):
        self.assertTrue(self.w.plant_wc.code.endswith('-WKC-0001'))
        self.assertTrue(self.w.mixer.code.endswith('-WKC-0002'))
        self.assertIn('-RTG-', self.w.routing.code)

    def test_routing_used_by_an_approved_bom_is_frozen_and_copyable(self):
        w = self.w
        ensure_editable(w.routing)
        make_bom(w, w.concrete, [(w.cement, 1)], routing=w.routing)
        with self.assertRaisesMessage(ValidationError, 'Copy it instead'):
            ensure_editable(w.routing)
        copy = copy_routing(w.routing, w.employee)
        self.assertNotEqual(copy.code, w.routing.code)
        self.assertEqual(list(copy.operations.values_list('sequence', 'name')), [(10, 'Batching'), (20, 'Mixing')])
        ensure_editable(copy)

    def test_draft_bom_does_not_freeze_routing(self):
        make_bom(self.w, self.w.concrete, [(self.w.cement, 1)], routing=self.w.routing, status=BOMStatus.DRAFT)
        ensure_editable(self.w.routing)

    def test_production_accounts(self):
        accounts = ProductionAccounts(self.w.company)
        self.assertEqual(accounts.wip(), self.w.wip)
        self.assertEqual(accounts.absorbed('OVERHEAD'), self.w.absorbed_overhead)
        self.assertEqual(accounts.inventory(self.w.concrete), self.w.fg_inventory)
        config = ProductionAccountingConfig.objects.get(company=self.w.company)
        config.scrap_loss_account = None
        config.save()
        with self.assertRaisesMessage(ValidationError, 'No scrap loss account'):
            ProductionAccounts(self.w.company).scrap_loss()


class WorkCenterAPITests(APIMixin, ProductionTestBase):
    URL = '/api/production/work-centers/'

    def test_crud_rates_and_history(self):
        w = self.w
        company = str(w.company.pk)
        lookups = self.client.get(f'{self.URL}lookups/', {'company': company}).json()['data']
        self.assertIn(str(w.plant.pk), {str(row['id']) for row in lookups['warehouses']})
        self.assertEqual({k['value'] for k in lookups['rate_bases']}, {'PER_HOUR', 'PER_UNIT'})

        response = self.client.post(f'{self.URL}create/', {
            'company': company, 'name': 'Line 2', 'kind': 'LINE', 'parent': str(w.plant_wc.pk),
            'warehouse': str(w.plant.pk), 'cost_center': str(w.plant_cost_center.pk)}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        pk = response.json()['data']['id']
        self.assertIsNone(response.json()['data']['current_rate'])

        response = self.client.post(f'{self.URL}{pk}/rates/', {
            'valid_from': str(TODAY), 'labour_rate': '10', 'machine_rate': '5', 'overhead_rate': '1'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        self.assertEqual(data['current_rate']['total_rate'], '16.000')
        rate_id = data['rates'][0]['id']
        self.assertContains(self.client.post(f'{self.URL}{pk}/rates/', {'valid_from': str(TODAY)}, format='json'),
                            'already has a rate starting', status_code=400)
        response = self.client.put(f'{self.URL}{pk}/rates/{rate_id}/', {'labour_rate': '12'}, format='json')
        self.assertEqual(response.json()['data']['current_rate']['labour_rate'], '12.000')
        response = self.client.delete(f'{self.URL}{pk}/rates/{rate_id}/delete/')
        self.assertEqual(response.json()['data']['rates'], [])

        response = self.client.put(f'{self.URL}{pk}/update/', {'name': 'Line Two'}, format='json')
        self.assertEqual(response.json()['data']['name'], 'Line Two')
        listing = self.client.get(f'{self.URL}fetch/', {'company': company, 'kind': 'LINE'}).json()
        self.assertEqual([r['name'] for r in listing['results']], ['Line Two'])
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'is_active': 'false'}).json()['results'], [])
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'search': 'mixer'}).json()['results'][0]['name'],
                         'Mixer 1')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        self.assertEqual(self.client.delete(f'{self.URL}{pk}/delete/').status_code, 200)

    def test_detail_shows_operations_and_used_centers_cannot_be_deleted(self):
        w = self.w
        detail = self.client.get(f'{self.URL}{w.plant_wc.pk}/detail/').json()['data']
        self.assertEqual(detail['operations'][0]['name'], 'Batching')
        self.assertEqual(detail['current_rate']['labour_rate'], '100.000')
        self.assertContains(self.client.delete(f'{self.URL}{w.plant_wc.pk}/delete/'), 'Deactivate it instead',
                            status_code=400)
        self.assertEqual(self.client.get(f'{self.URL}00000000-0000-0000-0000-000000000000/detail/').status_code, 404)

    def test_validation(self):
        w = self.w
        other = build_inventory(build_world('SL09', 'OTH', 'Other Co'))
        base = {'company': str(w.company.pk), 'name': 'X', 'cost_center': str(w.plant_cost_center.pk)}
        for extra, message in (
            ({'cost_center': str(other.plant_cost_center.pk)}, 'same company'),
            ({'warehouse': str(other.plant.pk)}, 'belongs to another company'),
            ({'capacity_uom': str(other.m3.pk)}, 'same company'),
            ({'hours_per_day': '25'}, 'less than or equal to 24'),
        ):
            with self.subTest(extra=extra):
                self.assertContains(self.client.post(f'{self.URL}create/', {**base, **extra}, format='json'),
                                    message, status_code=400)
        other_wc = WorkCenter.objects.create(company=other.company, name='Theirs', cost_center=other.plant_cost_center)
        self.assertContains(self.client.post(f'{self.URL}create/', {**base, 'parent': str(other_wc.pk)},
                                             format='json'), 'same company', status_code=400)
        self.assertContains(self.client.put(f'{self.URL}{w.plant_wc.pk}/update/', {'parent': str(w.mixer.pk)},
                                            format='json'), 'inside itself', status_code=400)
        self.assertEqual(self.client.get(f'{self.URL}{other_wc.pk}/detail/').status_code, 404)
        self.assertContains(self.client.get(f'{self.URL}lookups/', {'company': str(other.company.pk)}),
                            'company you have access to', status_code=400)


class RoutingAPITests(APIMixin, ProductionTestBase):
    URL = '/api/production/routings/'

    def _ops(self, *rows):
        return [{'sequence': s, 'name': n, 'work_center': str(wc.pk), 'setup_hours': '0.25',
                 'run_hours_per_unit': '0.1'} for s, n, wc in rows]

    def test_lifecycle(self):
        w = self.w
        lookups = self.client.get(f'{self.URL}lookups/', {'company': str(w.company.pk)}).json()['data']
        self.assertIn('Concrete M25', [i['name'] for i in lookups['items']])
        response = self.client.post(f'{self.URL}create/', {
            'company': str(w.company.pk), 'name': 'Generic',
            'operations': self._ops((10, 'Weigh', w.plant_wc), (20, 'Mix', w.mixer))}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        self.assertEqual(len(data['operations']), 2)
        self.assertFalse(data['in_use'])
        pk = data['id']
        response = self.client.put(f'{self.URL}{pk}/update/', {'operations': self._ops((10, 'Weigh', w.plant_wc))},
                                   format='json')
        self.assertEqual(response.json()['data']['operation_count'], 1)
        listing = self.client.get(f'{self.URL}fetch/', {'item': str(w.concrete.pk)}).json()['results']
        self.assertEqual({r['name'] for r in listing}, {'Generic', 'Concrete batching'})
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'search': 'gener', 'is_active': 'true'})
                         .json()['results'][0]['operation_count'], 1)
        copy = self.client.post(f'{self.URL}{pk}/copy/', {'name': 'Generic B'}, format='json')
        self.assertEqual(copy.status_code, 201)
        self.assertEqual(copy.json()['data']['name'], 'Generic B')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)
        self.assertEqual(self.client.delete(f'{self.URL}{pk}/delete/').status_code, 200)
        self.assertFalse(Routing.objects.filter(pk=pk).exists())

    def test_frozen_routing_and_validation(self):
        w = self.w
        make_bom(w, w.concrete, [(w.cement, 1)], routing=w.routing)
        url = f'{self.URL}{w.routing.pk}/'
        self.assertTrue(self.client.get(f'{url}detail/').json()['data']['in_use'])
        self.assertContains(self.client.put(f'{url}update/', {'operations': self._ops((10, 'X', w.mixer))},
                                            format='json'), 'Copy it instead', status_code=400)
        # Name and remarks stay editable on a frozen routing.
        self.assertEqual(self.client.put(f'{url}update/', {'remarks': 'note'}, format='json').status_code, 200)
        self.assertContains(self.client.delete(f'{url}delete/'), 'used by a BOM', status_code=400)
        base = {'company': str(w.company.pk), 'name': 'Bad'}
        w.mixer.is_active = False
        w.mixer.save()
        for ops, message in (
            ([], 'at least one operation'),
            (self._ops((10, 'A', w.plant_wc), (10, 'B', w.plant_wc)), 'share a sequence'),
            (self._ops((10, 'A', w.mixer)), 'inactive'),
        ):
            with self.subTest(message=message):
                self.assertContains(self.client.post(f'{self.URL}create/', {**base, 'operations': ops},
                                                     format='json'), message, status_code=400)
        other = build_inventory(build_world('SL08', 'OTR', 'Other Co'))
        theirs = WorkCenter.objects.create(company=other.company, name='Theirs', cost_center=other.plant_cost_center)
        self.assertContains(self.client.post(f'{self.URL}create/', {**base, 'operations': self._ops((1, 'A', theirs))},
                                             format='json'), 'another company', status_code=400)
        self.assertContains(self.client.post(f'{self.URL}create/', {**base, 'item': str(other.concrete.pk)},
                                             format='json'), 'same company', status_code=400)


class ConfigAPITests(APIMixin, ProductionTestBase):
    URL = '/api/production/production-config/'

    def test_fetch_lookups_and_save(self):
        w = self.w
        company = str(w.company.pk)
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'company': company}).status_code, 200)
        lookups = self.client.get(f'{self.URL}lookups/', {'company': company}).json()['data']
        self.assertEqual(lookups['account_rules']['wip_account'], ['ASSET'])
        self.assertIn(str(w.plant.pk), {str(row['id']) for row in lookups['warehouses']})
        response = self.client.post(f'{self.URL}save/', {'company': company, 'co_product_cost_method': 'QUANTITY'},
                                    format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(ProductionAccountingConfig.objects.get(company=w.company).co_product_cost_method, 'QUANTITY')
        self.assertContains(self.client.post(f'{self.URL}save/', {'company': company,
                                                                  'wip_account': str(w.absorbed_labour.pk)},
                                             format='json'), 'wip_account', status_code=400)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)


GATES = [
    ('get', '/api/production/work-centers/fetch/', ('work-centers', 'view')),
    ('post', '/api/production/work-centers/create/', ('work-centers', 'create')),
    ('put', '/api/production/work-centers/{id}/update/', ('work-centers', 'update')),
    ('post', '/api/production/work-centers/{id}/rates/', ('work-centers', 'update')),
    ('delete', '/api/production/work-centers/{id}/delete/', ('work-centers', 'delete')),
    ('get', '/api/production/routings/fetch/', ('routings', 'view')),
    ('post', '/api/production/routings/create/', ('routings', 'create')),
    ('post', '/api/production/routings/{id}/copy/', ('routings', 'create')),
    ('put', '/api/production/routings/{id}/update/', ('routings', 'update')),
    ('get', '/api/production/bom/fetch/', ('bom', 'view')),
    ('get', '/api/production/bom/{id}/cost-rollup/', ('bom', 'view')),
    ('post', '/api/production/bom/create/', ('bom', 'create')),
    ('post', '/api/production/bom/{id}/submit-approval/', ('bom', 'submit')),
    ('post', '/api/production/bom/{id}/new-version/', ('bom', 'create')),
    ('post', '/api/production/bom/{id}/archive/', ('bom', 'update')),
    ('delete', '/api/production/bom/{id}/delete/', ('bom', 'delete')),
    ('get', '/api/production/bom/get-model-history/', ('bom', 'audit-view-model')),
]


class PermissionGateTests(APIMixin, ProductionTestBase):

    def test_every_action_checks_its_feature(self):
        self.check_permission.return_value = False
        any_id = '00000000-0000-0000-0000-000000000000'
        for method, url, expected in GATES:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                response = getattr(self.client, method)(url.format(id=any_id), {}, format='json')
                self.assertEqual(response.status_code, 403, url)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, {expected})


class ImportTests(SimpleTestCase):

    def test_bom_handler_is_registered(self):
        from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT
        self.assertIn('Bill of Material', NOTIFICATION_APPROVAL_LINK_DICT)
