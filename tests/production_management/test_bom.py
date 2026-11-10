"""
Phase 5: BOM versions + approval, explosion and cost roll-up (M-04).

Hand-computed reference batch — 10 m3 of Concrete M25 along the routing:
  material   cement 30 pcs × 12 = 360; sand 5 m3 + 10% scrap = 5.5 × 20 = 110          → 470
  batching   (0.5 setup + 0.05 × 10) h = 1 h × (100 labour + 50 machine + 30 overhead) → 180
  mixing     per unit: 10 × 2 overhead                                                  →  20
  slurry     by-product 1 m3 × 15 recovery                                              → −15
  batch cost 470 + 200 − 15 = 655 → 65.50 per m3
"""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from inventory_management.models import UoMConversion
from production.bom.models import BillOfMaterial, BOMStatus, OutputType
from production.bom.utils import bom_service as service
from production.bom.utils.bom_explosion import bom_for, explode
from production.bom.utils.cost_rollup import rollup
from production.bom.utils.item_cost import current_unit_cost
from production.production_setup.models import ProductionAccountingConfig

from tests.production_management.base import ProductionTestBase, make_bom
from tests.sales_management.base import D, TODAY, APIMixin, build_inventory, build_world

SUBMIT = 'production.bom.utils.bom_service.submit_for_signatory'
BY, CO = OutputType.BY_PRODUCT, OutputType.CO_PRODUCT


class BOMMathsTests(ProductionTestBase):

    def concrete(self, outputs=((None, BY, 1, 0, 15),), **fields):
        w = self.w
        outputs = [(w.slurry if o is None else o, *rest) for o, *rest in outputs]
        return make_bom(w, w.concrete, [(w.cement, 30), (w.sand, 5, 10)], outputs, routing=w.routing, **fields)

    def test_reference_batch(self):
        result = rollup(self.concrete())
        self.assertEqual(result['totals'], {
            'material': D('470.00'), 'labour': D('100.00'), 'machine': D('50.00'), 'overhead': D('50.00'),
            'conversion': D('200.00'), 'by_product_recovery': D('15.00'), 'batch_cost': D('655.00'),
            'main_cost_share_percent': D('100.000'), 'main_cost': D('655.00'), 'unit_cost': D('65.50')})
        sand = next(r for r in result['rows'] if r['name'] == 'Sand')
        self.assertEqual((sand['net_quantity'], sand['quantity'], sand['cost'], sand['cost_source']),
                         (D('5.000'), D('5.500'), D('110.00'), 'average'))
        self.assertEqual([(o['name'], o['total']) for o in result['operations']],
                         [('Batching', D('180.00')), ('Mixing', D('20.00'))])
        self.assertEqual(result['outputs'][0]['cost'], D('15.00'))
        self.assertEqual(result['warnings'], [])

    def test_quantity_scales_and_older_rates_apply_on_older_dates(self):
        bom = self.concrete()
        self.assertEqual(rollup(bom, D('20'))['totals']['material'], D('940.00'))
        # Batching: 0.5 + 1.0 = 1.5 h × 180 = 270; mixing 40 → 310.
        self.assertEqual(rollup(bom, D('20'))['totals']['conversion'], D('310.00'))
        # 20 days ago the plant charged 80/40/20 = 140 an hour.
        self.assertEqual(rollup(bom, on_date=TODAY - timedelta(days=20))['totals']['conversion'], D('160.00'))
        result = rollup(bom, on_date=TODAY - timedelta(days=90))
        self.assertEqual(result['totals']['conversion'], D('0.00'))
        self.assertEqual(len(result['warnings']), 2)
        with self.assertRaisesMessage(ValidationError, 'greater than zero'):
            rollup(bom, D('0'))

    def test_co_products_by_bom_share_and_by_quantity(self):
        w = self.w
        bom = self.concrete(outputs=((None, BY, 1, 0, 15), (w.fines, CO, 2, 20, 0)))
        totals = rollup(bom)['totals']
        self.assertEqual((totals['main_cost'], totals['unit_cost'], totals['main_cost_share_percent']),
                         (D('524.00'), D('52.40'), D('80.000')))
        fines = rollup(bom)['outputs'][1]
        self.assertEqual((fines['cost'], fines['unit_cost']), (D('131.00'), D('65.50')))
        ProductionAccountingConfig.objects.filter(company=w.company).update(co_product_cost_method='QUANTITY')
        result = rollup(bom)
        # 10 m3 main + 2 m3 fines → 10/12 of 655.
        self.assertEqual(result['totals']['main_cost'], D('545.83'))
        self.assertEqual(result['outputs'][1]['cost'], D('109.17'))

    def test_multi_level_explosion_and_cost(self):
        w = self.w
        make_bom(w, w.mortar, [(w.cement, 10)], output_quantity='1', is_default=True)
        bom = make_bom(w, w.concrete, [(w.cement, 30), (w.sand, 5, 10), (w.mortar, 2)])
        tree = explode(bom)
        mortar = next(r for r in tree['rows'] if r['name'] == 'Mortar')
        child = next(r for r in tree['rows'] if r['parent'] == mortar['id'])
        self.assertEqual((mortar['level'], mortar['has_children'], child['level'], child['base_quantity']),
                         (0, True, 1, D('20.000')))
        # Raw requirements sum across levels: cement 30 + 20.
        self.assertEqual({r['name']: r['base_quantity'] for r in tree['requirements']},
                         {'Cement': D('50.000'), 'Sand': D('5.500')})
        result = rollup(bom)
        self.assertEqual(result['totals']['material'], D('710.00'))
        mortar_row = next(r for r in result['rows'] if r['name'] == 'Mortar')
        self.assertEqual((mortar_row['cost'], mortar_row['cost_source']), (D('240.00'), 'bom'))
        shallow = explode(bom, max_levels=1)
        self.assertNotIn(1, {r['level'] for r in shallow['rows']})
        self.assertEqual(rollup(bom, max_levels=1)['totals']['material'], D('710.00'))

    def test_producible_component_without_bom_is_costed_as_bought_and_flagged(self):
        w = self.w
        bom = make_bom(w, w.concrete, [(w.mortar, 1)], status=BOMStatus.DRAFT)
        row = explode(bom)['rows'][0]
        self.assertTrue(row['missing_bom'])
        result = rollup(bom)
        self.assertEqual(result['rows'][0]['cost_source'], 'none')
        self.assertIn('Mortar has no cost yet', result['warnings'][0])
        with patch(SUBMIT):
            _, warnings = service.submit_bom(bom, w.employee)
        self.assertIn('Mortar is producible but has no approved BOM', warnings[0])

    def test_cycle_is_refused_with_its_path(self):
        w = self.w
        make_bom(w, w.mortar, [(w.concrete, 1)], output_quantity='1')
        bom = make_bom(w, w.concrete, [(w.mortar, 1)], status=BOMStatus.DRAFT)
        with self.assertRaisesMessage(ValidationError, 'Concrete M25 → Mortar → Concrete M25'):
            explode(bom)
        with patch(SUBMIT), self.assertRaisesMessage(ValidationError, 'used inside its own BOM'):
            service.submit_bom(bom, w.employee)

    def test_component_units_convert_to_base(self):
        w = self.w
        from inventory_management.models import UnitOfMeasure
        bag = UnitOfMeasure.objects.create(company=w.company, name='Bag', symbol='bag')
        UoMConversion.objects.create(company=w.company, from_uom=bag, to_uom=w.uom, factor=D('50'))
        bom = make_bom(w, w.concrete, [])
        bom.components.create(item=w.cement, quantity=D('1'), uom=bag)
        row = rollup(bom)['rows'][0]
        self.assertEqual((row['quantity'], row['uom_symbol'], row['base_quantity'], row['cost']),
                         (D('1.000'), 'bag', D('50.000'), D('600.00')))

    def test_bom_for_prefers_the_default_family(self):
        w = self.w
        self.assertIsNone(bom_for(w.concrete))
        first = make_bom(w, w.concrete, [(w.cement, 1)])
        default = make_bom(w, w.concrete, [(w.cement, 2)], is_default=True, valid_from=TODAY - timedelta(days=60))
        self.assertEqual(bom_for(w.concrete), default)
        make_bom(w, w.concrete, [(w.cement, 3)], valid_from=TODAY + timedelta(days=5))
        self.assertEqual(bom_for(w.concrete), default)
        # A superseded version stays in force until its approved successor starts.
        default.status = BOMStatus.SUPERSEDED
        default.save()
        successor = make_bom(w, w.concrete, [(w.cement, 4)], is_default=True, code=default.code, version=2,
                             previous_version=default, valid_from=TODAY + timedelta(days=3))
        self.assertEqual(bom_for(w.concrete), default)
        self.assertEqual(bom_for(w.concrete, TODAY + timedelta(days=3)), successor)
        self.assertEqual(bom_for(w.concrete, TODAY - timedelta(days=1)), default)
        # Archiving the successor takes the whole family out.
        successor.status = BOMStatus.ARCHIVED
        successor.is_default = False
        successor.save()
        self.assertEqual(bom_for(w.concrete), first)

    def test_item_cost_fallbacks(self):
        w = self.w
        self.assertEqual(current_unit_cost(w.cement), (D('12'), 'average'))
        self.assertEqual(current_unit_cost(w.fines), (D('0'), 'none'))
        from inventory_management.stock_management.models import WarehouseStockBalance
        WarehouseStockBalance.objects.filter(item=w.cement).update(quantity=0, total_value=0)
        self.assertEqual(current_unit_cost(w.cement), (D('12.000'), 'last_receipt'))
        from inventory_management.models import ItemSupplier
        from supplier_management.models import Supplier
        supplier = Supplier.objects.create(company=w.company, supplier_name='Fines Co')
        ItemSupplier.objects.create(item=w.fines, supplier=supplier, last_purchase_price=D('7'))
        self.assertEqual(current_unit_cost(w.fines), (D('7'), 'last_purchase'))

    def test_by_product_recovery_above_cost_floors_at_zero(self):
        w = self.w
        bom = make_bom(w, w.concrete, [(w.cement, 1)], [(w.slurry, BY, 1, 0, 1000)])
        result = rollup(bom)
        self.assertEqual(result['totals']['batch_cost'], D('0.00'))
        self.assertIn('exceeds its cost', result['warnings'][0])


class BOMLifecycleTests(ProductionTestBase):

    def test_submit_approve_new_version_supersede_archive(self):
        w = self.w
        v1 = make_bom(w, w.concrete, [(w.cement, 30)], status=BOMStatus.DRAFT, is_default=True)
        with patch(SUBMIT) as signatory:
            v1, warnings = service.submit_bom(v1, w.employee)
        self.assertEqual((v1.status, warnings), (BOMStatus.PENDING_APPROVAL, []))
        signatory.assert_called_once()
        with patch('production.bom.utils.bom_service.final_approver', return_value=w.approver):
            service.BOMApprovalHandler.post_approval_logic(v1.pk)
        v1.refresh_from_db()
        self.assertEqual((v1.status, v1.approved_by), (BOMStatus.APPROVED, w.approver))
        self.assertEqual(service.BOMApprovalHandler.get_main_status(v1.pk), 'approved')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            service.approve_bom(v1)

        v2 = service.new_version(v1, w.employee)
        self.assertEqual((v2.version, v2.code, v2.status, v2.is_default), (2, v1.code, BOMStatus.DRAFT, True))
        self.assertEqual(v2.components.get().quantity, D('30'))
        with self.assertRaisesMessage(ValidationError, 'already exists'):
            service.new_version(v1, w.employee)
        with self.assertRaisesMessage(ValidationError, 'only be made from the approved'):
            service.new_version(v2, w.employee)
        self.assertEqual(v2.valid_from, TODAY)
        with self.assertRaisesMessage(ValidationError, 'cannot start before'):
            service.new_version(make_bom(w, w.mortar, [(w.cement, 1)]), w.employee, TODAY - timedelta(days=40))

        with patch(SUBMIT):
            service.submit_bom(v2, w.employee)
        service.approve_bom(v2, w.approver)
        v1.refresh_from_db()
        self.assertEqual(v1.status, BOMStatus.SUPERSEDED)
        with self.assertRaisesMessage(ValidationError, 'Only an approved'):
            service.archive_bom(v1, w.employee)
        v2 = service.archive_bom(BillOfMaterial.objects.get(pk=v2.pk), w.employee)
        self.assertEqual((v2.status, v2.is_default), (BOMStatus.ARCHIVED, False))

    def test_rejection_and_resubmit(self):
        w = self.w
        bom = make_bom(w, w.concrete, [(w.cement, 30)], status=BOMStatus.PENDING_APPROVAL)
        with patch('production.bom.utils.bom_service.rejection_of', return_value=(w.approver, 'Too much cement')):
            service.BOMApprovalHandler.post_rejection_logic(bom.pk)
        bom.refresh_from_db()
        self.assertEqual((bom.status, bom.rejection_reason), (BOMStatus.REJECTED, 'Too much cement'))
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            service.BOMApprovalHandler.post_rejection_logic(bom.pk)
        with patch(SUBMIT):
            bom, _ = service.submit_bom(bom, w.employee)
        self.assertEqual((bom.status, bom.rejection_reason), (BOMStatus.PENDING_APPROVAL, ''))
        with patch(SUBMIT), self.assertRaisesMessage(ValidationError, 'Only a draft or rejected'):
            service.submit_bom(bom, w.employee)

    def test_submit_guards(self):
        w = self.w
        empty = make_bom(w, w.concrete, [], status=BOMStatus.DRAFT)
        with patch(SUBMIT), self.assertRaisesMessage(ValidationError, 'at least one component'):
            service.submit_bom(empty, w.employee)
        greedy = make_bom(w, w.concrete, [(w.cement, 1)], [(w.fines, CO, 1, 100, 0)], status=BOMStatus.DRAFT)
        with patch(SUBMIT), self.assertRaisesMessage(ValidationError, 'leave part of the cost'):
            service.submit_bom(greedy, w.employee)

    def test_approving_a_default_takes_the_default_from_other_families(self):
        w = self.w
        old = make_bom(w, w.concrete, [(w.cement, 1)], is_default=True)
        new = make_bom(w, w.concrete, [(w.cement, 2)], is_default=True, status=BOMStatus.PENDING_APPROVAL)
        service.approve_bom(new, w.approver)
        old.refresh_from_db()
        self.assertFalse(old.is_default)


class BOMAPITests(APIMixin, ProductionTestBase):
    URL = '/api/production/bom/'

    def payload(self, **extra):
        w = self.w
        return {'company': str(w.company.pk), 'name': 'M25 standard', 'item': str(w.concrete.pk),
                'output_quantity': '10', 'routing': str(w.routing.pk), 'valid_from': str(TODAY),
                'is_default': True,
                'components': [
                    {'item': str(w.cement.pk), 'quantity': '30', 'operation_sequence': 10},
                    {'item': str(w.sand.pk), 'quantity': '5', 'scrap_percent': '10', 'issue_method': 'BACKFLUSH'}],
                'outputs': [{'item': str(w.slurry.pk), 'output_type': 'BY_PRODUCT', 'quantity': '1',
                             'recovery_unit_value': '15', 'cost_share_percent': '50'}],
                **extra}

    def test_lifecycle(self):
        w = self.w
        company = str(w.company.pk)
        lookups = self.client.get(f'{self.URL}lookups/', {'company': company}).json()['data']
        self.assertIn('Concrete M25', [i['name'] for i in lookups['producible_items']])
        self.assertEqual(lookups['routings'][0]['operations'][0]['sequence'], 10)
        items = self.client.get(f'{self.URL}items/', {'company': company, 'search': 'cem'}).json()['data']
        self.assertEqual([i['name'] for i in items], ['Cement'])

        response = self.client.post(f'{self.URL}create/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        pk = data['id']
        self.assertEqual((data['version'], data['output_uom_symbol'], data['main_cost_share']), (1, 'm3', '100.000'))
        # A by-product never carries a cost share.
        self.assertEqual(data['outputs'][0]['cost_share_percent'], '0.000')
        self.assertEqual([c['item_name'] for c in data['components']], ['Cement', 'Sand'])

        response = self.client.put(f'{self.URL}{pk}/update/', {'name': 'M25 site mix'}, format='json')
        self.assertEqual(response.json()['data']['name'], 'M25 site mix')
        self.assertEqual(len(response.json()['data']['components']), 2)

        rollup_data = self.client.get(f'{self.URL}{pk}/cost-rollup/').json()['data']
        self.assertEqual(rollup_data['totals']['unit_cost'], 65.5)
        tree = self.client.get(f'{self.URL}{pk}/explode/', {'quantity': '20', 'levels': '1'}).json()['data']
        self.assertEqual(tree['requirements'][0]['base_quantity'], 60)
        for bad in ({'quantity': 'abc'}, {'quantity': '-1'}, {'date': '2026-13-01'}, {'levels': '0'},
                    {'quantity': 'NaN'}):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.get(f'{self.URL}{pk}/cost-rollup/', bad).status_code, 400)

        with patch(SUBMIT):
            response = self.client.post(f'{self.URL}{pk}/submit-approval/')
        self.assertEqual(response.json()['data']['status'], 'PENDING_APPROVAL')
        self.assertEqual(response.json()['warnings'], [])
        self.assertContains(self.client.put(f'{self.URL}{pk}/update/', {'name': 'X'}, format='json'),
                            'cannot be changed', status_code=400)
        self.assertContains(self.client.delete(f'{self.URL}{pk}/delete/'), 'Only a draft', status_code=400)
        service.approve_bom(BillOfMaterial.objects.get(pk=pk), w.approver)

        response = self.client.post(f'{self.URL}{pk}/new-version/', {'valid_from': str(TODAY + timedelta(days=1))},
                                    format='json')
        self.assertEqual(response.status_code, 201, response.content)
        v2 = response.json()['data']
        self.assertEqual([v['version'] for v in v2['versions']], [2, 1])
        self.assertContains(self.client.put(f'{self.URL}{v2["id"]}/update/', {'item': str(w.mortar.pk)},
                                            format='json'), 'Fixed for later versions', status_code=400)
        self.assertContains(self.client.put(f'{self.URL}{v2["id"]}/update/',
                                            {'valid_from': str(TODAY - timedelta(days=400))}, format='json'),
                            'Cannot start before v1', status_code=400)
        latest = self.client.get(f'{self.URL}fetch/', {'company': company, 'latest': 'true'}).json()['results']
        self.assertEqual([r['version'] for r in latest], [2])
        self.assertEqual(len(self.client.get(f'{self.URL}fetch/', {'item': str(w.concrete.pk)}).json()['results']), 2)
        self.assertEqual(len(self.client.get(f'{self.URL}fetch/', {'status': 'APPROVED', 'search': 'm25'})
                             .json()['results']), 1)
        self.assertContains(self.client.get(f'{self.URL}fetch/', {'status': 'LIVE'}), 'Unknown status',
                            status_code=400)
        self.assertEqual(self.client.delete(f'{self.URL}{v2["id"]}/delete/').status_code, 200)
        self.assertEqual(self.client.post(f'{self.URL}{pk}/archive/').json()['data']['status'], 'ARCHIVED')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/detail/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)

    def test_validation(self):
        w = self.w
        other = build_inventory(build_world('SL07', 'OTB', 'Other Co'))
        cases = (
            ({'item': str(w.cement.pk)}, 'not marked as producible'),
            ({'item': str(other.concrete.pk)}, 'same company'),
            ({'output_quantity': '0'}, 'greater than zero'),
            ({'output_uom': str(other.m3.pk)}, 'same company'),
            ({'components': [{'item': str(w.concrete.pk), 'quantity': '1'}]}, 'cannot be part of its own BOM'),
            ({'components': [{'item': str(other.cement.pk), 'quantity': '1'}]}, 'belongs to another company'),
            ({'components': [{'item': str(w.cement.pk), 'quantity': '0'}]}, 'quantity above zero'),
            ({'components': [{'item': str(w.cement.pk), 'quantity': '1', 'operation_sequence': 99}]},
             'operation 99 is not on the routing'),
            ({'components': [{'item': str(w.cement.pk), 'quantity': '1', 'scrap_percent': '120'}]},
             'less than or equal to 99'),
            ({'outputs': [{'item': str(w.fines.pk), 'output_type': 'CO_PRODUCT', 'quantity': '1',
                           'cost_share_percent': '100'}]}, 'leave part of the cost'),
            ({'outputs': [{'item': str(w.fines.pk), 'quantity': '1'}, {'item': str(w.fines.pk), 'quantity': '2'}]},
             'listed twice'),
            ({'outputs': [{'item': str(w.fines.pk), 'quantity': '0'}]}, 'quantity above zero'),
        )
        for extra, message in cases:
            with self.subTest(message=message):
                self.assertContains(self.client.post(f'{self.URL}create/', self.payload(**extra), format='json'),
                                    message, status_code=400)
        from production.production_setup.models import Routing
        mortar_routing = Routing.objects.create(company=w.company, name='Mortar', item=w.mortar)
        self.assertContains(self.client.post(f'{self.URL}create/', self.payload(routing=str(mortar_routing.pk)),
                                             format='json'), 'routing of another item', status_code=400)
        inactive = Routing.objects.create(company=w.company, name='Old', is_active=False)
        self.assertContains(self.client.post(f'{self.URL}create/', self.payload(routing=str(inactive.pk)),
                                             format='json'), 'inactive', status_code=400)
        theirs = Routing.objects.create(company=other.company, name='Theirs')
        self.assertContains(self.client.post(f'{self.URL}create/', self.payload(routing=str(theirs.pk)),
                                             format='json'), 'same company', status_code=400)

        pk = self.client.post(f'{self.URL}create/', self.payload(), format='json').json()['data']['id']
        generic = Routing.objects.create(company=w.company, name='Generic')
        self.assertContains(self.client.put(f'{self.URL}{pk}/update/', {'routing': str(generic.pk)}, format='json'),
                            'which the new routing does not have', status_code=400)
        theirs_bom = make_bom(other, other.concrete, [(other.cement, 1)])
        self.assertEqual(self.client.get(f'{self.URL}{theirs_bom.pk}/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.URL}{theirs_bom.pk}/cost-rollup/').status_code, 400)
