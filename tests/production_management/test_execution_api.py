"""Phase 6a: permission gates, error envelopes and request resolution for the production execution APIs."""
from django.core.exceptions import ValidationError

from production.execution.views import resolve
from production.production_order.utils import production_order_service as orders

from tests.production_management.base import ExecutionTestBase
from tests.sales_management.base import D, APIMixin, build_inventory, build_world

NOWHERE = '00000000-0000-0000-0000-000000000000'

GATES = [
    ('get', '/api/production/production-orders/fetch/', ('production-orders', 'view')),
    ('post', '/api/production/production-orders/create/', ('production-orders', 'create')),
    ('post', '/api/production/production-orders/from-sales-line/', ('production-orders', 'create')),
    ('put', '/api/production/production-orders/{id}/update/', ('production-orders', 'update')),
    ('delete', '/api/production/production-orders/{id}/delete/', ('production-orders', 'delete')),
    ('post', '/api/production/production-orders/{id}/submit-approval/', ('production-orders', 'submit')),
    ('post', '/api/production/production-orders/{id}/release/', ('production-orders', 'release')),
    ('post', '/api/production/production-orders/{id}/complete/', ('production-orders', 'complete')),
    ('post', '/api/production/production-orders/{id}/cancel/', ('production-orders', 'cancel')),
    ('get', '/api/production/production-issues/fetch/', ('production-execution', 'view')),
    ('post', '/api/production/production-issues/create/', ('production-execution', 'create')),
    ('post', '/api/production/production-issues/{id}/post/', ('production-execution', 'post')),
    ('post', '/api/production/production-issues/{id}/cancel/', ('production-execution', 'cancel')),
    ('post', '/api/production/operation-logs/create/', ('production-execution', 'create')),
    ('post', '/api/production/production-receipts/{id}/submit-approval/', ('production-execution', 'submit')),
    ('post', '/api/production/production-receipts/{id}/qc-release/', ('production-execution', 'qc')),
    ('post', '/api/production/production-receipts/{id}/qc-reject/', ('production-execution', 'qc')),
    ('get', '/api/production/production-costing/fetch/', ('production-costing', 'view')),
    ('post', '/api/production/production-costing/{id}/close/', ('production-costing', 'close')),
    ('post', '/api/production/production-costing/{id}/reopen/', ('production-costing', 'reopen')),
    ('get', '/api/production/production-costing/{id}/get-history/', ('production-costing', 'audit-view')),
    ('get', '/api/production/production-costing/get-model-history/', ('production-costing', 'audit-view-model')),
]


class GateAndErrorTests(APIMixin, ExecutionTestBase):

    def test_every_action_checks_its_feature(self):
        self.check_permission.return_value = False
        for method, url, expected in GATES:
            with self.subTest(url=url):
                self.check_permission.reset_mock()
                response = getattr(self.client, method)(url.format(id=NOWHERE), {}, format='json')
                self.assertEqual(response.status_code, 403, url)
                checked = {(c.kwargs['feature'], c.kwargs['action']) for c in self.check_permission.call_args_list}
                self.assertEqual(checked, {expected})

    def test_unknown_records_answer_with_an_error(self):
        calls = [
            ('get', 'production-orders/{id}/availability/'), ('put', 'production-orders/{id}/update/'),
            ('delete', 'production-orders/{id}/delete/'), ('post', 'production-orders/{id}/submit-approval/'),
            ('post', 'production-orders/{id}/release/'), ('post', 'production-orders/{id}/complete/'),
            ('post', 'production-orders/{id}/cancel/'), ('get', 'production-orders/{id}/get-history/'),
            ('post', 'production-orders/create/'), ('get', 'production-orders/lookups/'),
            ('get', 'production-issues/{id}/detail/'), ('put', 'production-issues/{id}/update/'),
            ('delete', 'production-issues/{id}/delete/'), ('post', 'production-issues/{id}/post/'),
            ('post', 'production-issues/{id}/cancel/'), ('get', 'production-issues/{id}/get-history/'),
            ('post', 'production-issues/create/'), ('post', 'operation-logs/create/'),
            ('post', 'operation-logs/{id}/cancel/'), ('get', 'operation-logs/{id}/get-history/'),
            ('put', 'production-receipts/{id}/update/'), ('delete', 'production-receipts/{id}/delete/'),
            ('post', 'production-receipts/{id}/submit-approval/'), ('post', 'production-receipts/{id}/qc-release/'),
            ('post', 'production-receipts/{id}/qc-reject/'), ('post', 'production-receipts/{id}/cancel/'),
            ('get', 'production-receipts/{id}/get-history/'), ('post', 'production-receipts/create/'),
            ('get', 'production-costing/{id}/cost/'), ('post', 'production-costing/{id}/close/'),
            ('post', 'production-costing/{id}/reopen/'),
        ]
        for method, path in calls:
            with self.subTest(path=path):
                response = getattr(self.client, method)(f'/api/production/{path.format(id=NOWHERE)}', {}, format='json')
                self.assertIn(response.status_code, (400, 404), path)
                self.assertIn('error', response.json())
        for params in ({'status': 'LIVE'}, {'item': 'x'}):
            self.assertEqual(self.client.get('/api/production/production-orders/fetch/', params).status_code, 400)
        self.assertEqual(self.client.get('/api/production/production-costing/fetch/', {'status': 'x'}).status_code, 200)
        self.assertEqual(self.client.get('/api/production/production-issues/fetch/', {'order': 'x'}).status_code, 400)
        self.assertEqual(self.client.get('/api/production/operation-logs/fetch/', {'order': 'x'}).status_code, 400)
        self.assertEqual(self.client.get('/api/production/production-receipts/fetch/', {'order': 'x'}).status_code, 400)
        self.assertContains(self.client.post('/api/production/production-orders/{}/release/'.format(
            self.new_order().pk), {'date': '10/11/2026'}, format='json'), 'YYYY-MM-DD', status_code=400)


class ResolveAndHeaderTests(ExecutionTestBase):

    def test_resolve_checks_bins_batches_and_dates(self):
        from inventory_management.models import Batch
        from inventory_management.warehouse_management.models import BinLocation
        w = self.w
        bin_ = BinLocation.objects.create(warehouse=w.plant, code='B1', name='Bay 1')
        other_bin = BinLocation.objects.create(warehouse=w.warehouse, code='B2', name='Bay 2')
        batch = Batch.objects.create(company=w.company, item=w.cement, batch_number='L1')
        out = resolve(w.company, {'warehouse': str(w.plant.pk), 'issue_date': '2026-01-02', 'lines': [
            {'bin': bin_.pk, 'batch': str(batch.pk), 'manufacture_date': '2026-01-01'}]})
        self.assertEqual((out['warehouse'], out['lines'][0]['bin'], out['lines'][0]['batch']), (w.plant, bin_, batch))
        self.assertEqual(str(out['issue_date']), '2026-01-02')
        for data, message in (
            ({'warehouse': str(w.plant.pk), 'lines': [{'bin': other_bin.pk}]}, 'not in the chosen warehouse'),
            ({'lines': [{'batch': '00000000-0000-0000-0000-000000000000'}]}, 'batch was not found'),
            ({'receipt_date': 'soon', 'lines': []}, 'YYYY-MM-DD'),
        ):
            with self.subTest(message=message), self.assertRaisesMessage(ValidationError, message):
                resolve(w.company, data)

    def test_header_must_stay_in_the_company(self):
        w = self.w
        other = build_inventory(build_world(ref='OT01', short='OTH', name='Other Co'))
        for data, message in (
            ({'warehouse': other.plant}, 'Belongs to another company'),
            ({'cost_center': other.plant_cost_center}, 'Must belong to the same company'),
        ):
            with self.subTest(message=message), self.assertRaisesMessage(ValidationError, message):
                self.new_order(**data)
        with self.assertRaisesMessage(ValidationError, 'Must belong to the same company'):
            orders.save_order(w.company, w.employee, {'item': other.concrete, 'quantity': D('1')})
        from production.production_setup.models import ProductionAccountingConfig
        w.plant_wc.warehouse = None
        w.plant_wc.save()
        ProductionAccountingConfig.objects.filter(company=w.company).update(default_plant_warehouse=None)
        with self.assertRaisesMessage(ValidationError, 'Choose the plant store'):
            self.new_order()
