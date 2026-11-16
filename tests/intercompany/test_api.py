"""Phase 7a (I-01): relation validation, API, scoping; link summaries on detail endpoints."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from accounting.intercompany.models import IntercompanyRelation
from accounting.intercompany.utils.intercompany_service import _fields, validate_relation

from tests.intercompany.base import D, IntercompanyTestBase

BASE = '/api/intercompany/relations/'


class RelationValidationTests(IntercompanyTestBase):

    def assertRefused(self, field, message, **change):
        data = {**_fields(self.relation), **change}
        with self.assertRaises(ValidationError) as ctx:
            validate_relation(data)
        self.assertIn(field, ctx.exception.message_dict)
        self.assertIn(message, ' '.join(ctx.exception.message_dict[field]))

    def test_valid_relation_passes(self):
        validate_relation(_fields(self.relation))

    def test_each_rule(self):
        s, b = self.s, self.b
        self.assertRefused('buyer_company', 'cannot trade with itself', buyer_company=s.company)
        self.assertRefused('due_from_account', 'belongs to another company', due_from_account=self.due_to)
        self.assertRefused('due_from_account', 'must be asset', due_from_account=s.revenue)
        self.assertRefused('due_to_account', 'must be liability', due_to_account=b.cogs)
        self.assertRefused('due_to_account', 'must be liability', due_to_account=b.inventory)
        self.assertRefused('ic_revenue_account', 'must be income', ic_revenue_account=s.cogs)
        self.assertRefused('buyer_vendor', 'is not a Buyer Co vendor', buyer_vendor=self._seller_vendor())
        self.assertRefused('receiving_warehouse', 'is not a Buyer Co warehouse', receiving_warehouse=s.warehouse)
        self.assertRefused('buyer_agent', 'is not a Buyer Co employee', buyer_agent=s.employee)
        self.assertRefused('seller_customer', 'must be an inter-company customer', seller_customer=self._plain_customer())
        self.assertRefused('price_list', 'inter-company price list', price_list=self._sales_list())
        self.assertRefused('buyer_vendor', 'Choose the vendor', buyer_vendor=None)

    def test_chart_spellings_income_and_equity_liabilities_are_accepted(self):
        from tests.intercompany.base import _account
        validate_relation({**_fields(self.relation),
                           'due_to_account': _account(self.b, '2095', 'Due to (EL)', 'EQUITY & LIABILITIES', 'CREDIT'),
                           'ic_revenue_account': _account(self.s, '4060', 'IC Income', 'INCOME', 'CREDIT')})

    def test_currency_and_cost_center(self):
        from accounting.models import CompanyAccountingConfig, Currency
        from inventory_management.warehouse_management.models import Warehouse
        usd = Currency.objects.create(company=self.b.company, code='USD', name='Dollar', symbol='$', precision=2)
        CompanyAccountingConfig.objects.filter(company=self.b.company).update(currency=usd)
        self.assertRefused('buyer_company', 'needs one currency')
        # A warehouse owned only through its cost center stops being the buyer's without one.
        Warehouse.objects.filter(pk=self.b.warehouse.pk).update(cost_center=None)
        self.b.warehouse.refresh_from_db()
        self.assertRefused('receiving_warehouse', 'is not a Buyer Co warehouse', receiving_warehouse=self.b.warehouse)

    def _seller_vendor(self):
        from supplier_management.models import Supplier
        return Supplier.objects.create(company=self.s.company, supplier_name='X', office_address='', bank_name='',
                                       branch_name='', account_name='', account_no='', bank_routing_no='')

    def _plain_customer(self):
        from customer_management.models import Customer
        return Customer.objects.create(company=self.s.company, customer_name='Plain')

    def _sales_list(self):
        from sales.pricing.models import PriceList
        from tests.sales_management.base import TODAY
        return PriceList.objects.create(company=self.s.company, name='Retail', kind='SALES', valid_from=TODAY)


class RelationAPITests(IntercompanyTestBase):

    def setUp(self):
        super().setUp()
        self.companies = [self.s.company, self.b.company]
        token = {'valid': True, 'user_id': self.s.employee.employee_id, 'username': 'ic_user',
                 'employee_id': self.s.employee.employee_id, 'company_reference_id': self.s.company.reference_id,
                 'is_admin': False, 'is_blocked': False, 'is_verified': True, 'is_active': True,
                 'is_staff': False, 'is_superuser': False, 'permissions': [], 'groups': []}
        for target, kwargs in (
            ('authentication.client.HRMAuthClient.validate_token', {'return_value': token}),
            ('authentication.user_handler.UserHandler.prepare_user_data',
             {'return_value': {'user_id': self.s.employee.employee_id}}),
            ('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
             {'side_effect': lambda *a, **k: (self.s.company, self.companies)}),
            ('permission_manager.client.HRMPermissionClient.check_user_permission', {'return_value': True}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ic-test')

    def payload(self, **change):
        r = self.relation
        return {'company': str(r.company_id), 'buyer_company': str(r.buyer_company_id),
                'seller_customer': str(r.seller_customer_id), 'due_from_account': str(r.due_from_account_id),
                'buyer_vendor': str(r.buyer_vendor_id), 'due_to_account': str(r.due_to_account_id),
                'receiving_warehouse': str(r.receiving_warehouse_id), 'buyer_agent': str(r.buyer_agent_id),
                **change}

    def test_fetch_detail_lookups(self):
        body = self.client.get(BASE + 'fetch/').json()
        self.assertEqual(len(body['results']), 1)
        self.assertEqual(body['results'][0]['buyer_name'], 'Buyer Co')
        detail = self.client.get(f'{BASE}{self.relation.pk}/detail/').json()['data']
        self.assertEqual(detail['due_from']['code'], self.due_from.code)
        self.assertEqual(len(detail['item_maps']), 1)
        lookups = self.client.get(BASE + 'lookups/', {'seller': self.s.company.pk, 'buyer': self.b.company.pk}).json()
        self.assertIn('data', lookups, lookups)
        self.assertEqual([c['customer_name'] for c in lookups['data']['seller']['customers']], ['Buyer Co'])
        self.assertIn(self.due_to.code, [a['code'] for a in lookups['data']['buyer']['liability_accounts']])
        self.assertEqual(self.client.get(BASE + 'fetch/', {'search': 'zzz'}).json()['results'], [])

    def test_create_needs_both_companies_and_a_free_pair(self):
        self.relation.delete()
        self.companies = [self.s.company]
        res = self.client.post(BASE + 'create/', self.payload(), format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('buying company you have access to', str(res.json()))
        self.companies = [self.s.company, self.b.company]
        res = self.client.post(BASE + 'create/', self.payload(), format='json')
        self.assertEqual(res.status_code, 201, res.json())
        again = self.client.post(BASE + 'create/', self.payload(), format='json')
        self.assertEqual(again.status_code, 400)

    def test_create_reports_field_errors(self):
        self.relation.delete()
        res = self.client.post(BASE + 'create/', self.payload(due_to_account=str(self.b.inventory.pk)), format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('must be liability', str(res.json()))

    def test_update_deactivate_and_fixed_companies(self):
        url = f'{BASE}{self.relation.pk}/update/'
        res = self.client.patch(url, {'is_active': False, 'notes': 'Paused'}, format='json')
        self.assertEqual(res.status_code, 200, res.json())
        self.assertFalse(IntercompanyRelation.objects.get(pk=self.relation.pk).is_active)
        res = self.client.patch(url, {'buyer_company': str(self.s.company.pk)}, format='json')
        self.assertEqual(res.status_code, 400)
        self.companies = [self.s.company]
        res = self.client.patch(url, {'notes': 'x'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('access to both companies', str(res.json()))

    def test_item_maps(self):
        url = f'{BASE}{self.relation.pk}/item-maps/'
        res = self.client.post(url, {'seller_item': str(self.s.sand.pk), 'buyer_item': str(self.buyer_sand.pk),
                                     'buyer_uom': str(self.b.m3.pk)}, format='json')
        self.assertEqual(res.status_code, 201, res.json())
        self.assertEqual(len(res.json()['data']['item_maps']), 2)
        dup = self.client.post(url, {'seller_item': str(self.s.sand.pk), 'buyer_item': str(self.b.sand.pk)},
                               format='json')
        self.assertIn('already mapped', str(dup.json()))
        wrong = self.client.post(url, {'seller_item': str(self.b.sand.pk), 'buyer_item': str(self.s.sand.pk)},
                                 format='json')
        self.assertEqual(wrong.status_code, 400)
        map_id = res.json()['data']['item_maps'][0]['id']
        res = self.client.delete(f'{url}{map_id}/delete/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.json()['data']['item_maps']), 1)
        self.assertEqual(self.client.delete(f'{url}{map_id}/delete/').status_code, 400)

    def test_links_and_document_summaries(self):
        order = self.approve(self.order())
        delivery = self.deliver(order, ['10'])
        invoice = self.invoice([delivery])
        links = self.client.get(f'{BASE}{self.relation.pk}/links/').json()['results']
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]['order_no'], order.order_no)
        self.assertEqual(links[0]['deliveries'][0]['grn_no'], delivery.intercompany_link.grn_no)
        self.assertEqual(links[0]['invoices'][0]['status'], 'AWAITING_GRN')
        awaiting = self.client.get(f'{BASE}{self.relation.pk}/links/', {'status': 'AWAITING_GRN'}).json()['results']
        self.assertEqual(len(awaiting), 1)
        so = self.client.get(f'/api/sales/sales-orders/{order.pk}/detail/').json()['data']
        self.assertEqual(so['intercompany']['kind'], 'purchase_order')
        inv = self.client.get(f'/api/sales/invoices/{invoice.pk}/detail/').json()['data']
        self.assertEqual(inv['intercompany']['link_status'], 'AWAITING_GRN')

    def test_unknown_relation_and_history(self):
        import uuid
        self.assertEqual(self.client.get(f'{BASE}{uuid.uuid4()}/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{BASE}{self.relation.pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(BASE + 'get-model-history/').status_code, 200)
