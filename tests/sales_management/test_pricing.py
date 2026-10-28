"""Phase 2: price lists (P-01…P-05) and the shared document totals calculator."""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from customer_management.models import Customer, CustomerGroup
from inventory_management.models import UoMConversion
from sales.common.document_totals import compute_document, compute_line
from sales.pricing.models import PriceList, PriceListKind, PriceListLine, PriceListStatus
from sales.pricing.utils import price_list_service as service
from sales.pricing.utils.pricing_engine import check_discount, resolve_price

from tests.sales_management.base import D, TODAY, APIMixin, SalesTestBase

SUBMIT = 'sales.pricing.utils.price_list_service.submit_for_signatory'


def make_list(w, lines, status=PriceListStatus.APPROVED, **fields):
    fields.setdefault('name', 'Standard')
    fields.setdefault('valid_from', TODAY - timedelta(days=30))
    price_list = PriceList.objects.create(company=w.company, status=status, **fields)
    for item, price, *rest in lines:
        min_qty = rest[0] if rest else 0
        uom = rest[1] if len(rest) > 1 else item.sale_uom
        PriceListLine.objects.create(price_list=price_list, item=item, uom=uom, min_quantity=min_qty,
                                     unit_price=price)
    return price_list


class DocumentTotalsTests(SimpleTestCase):

    def test_line_discount_percent_amount_and_vat(self):
        totals = compute_line(10, '150', discount_percent=10, tax_rate=15)
        self.assertEqual((totals.gross, totals.line_discount, totals.net, totals.tax, totals.total),
                         (D('1500.00'), D('150.00'), D('1350.00'), D('202.50'), D('1552.50')))
        self.assertEqual(compute_line(3, '10', discount_percent=50, discount_amount=4).line_discount, D('4.00'))

    def test_header_discount_is_spread_and_vat_follows_it(self):
        doc = compute_document([
            {'quantity': 1, 'unit_price': 100, 'tax_rate': 15},
            {'quantity': 2, 'unit_price': 100, 'tax_rate': 0},
        ], header_discount_amount=10)
        self.assertEqual([l.header_discount for l in doc.lines], [D('3.33'), D('6.67')])
        self.assertEqual((doc.net, doc.tax, doc.total, doc.discount), (D('290.00'), D('14.50'), D('304.50'), D('10.00')))
        self.assertEqual(compute_document([{'quantity': 4, 'unit_price': 25}], header_discount_percent=10).net, D('90.00'))

    def test_bad_inputs(self):
        for kwargs, message in (({'quantity': -1, 'unit_price': 1}, 'negative'),
                                ({'quantity': 1, 'unit_price': 1, 'discount_percent': 101}, 'between 0 and 100'),
                                ({'quantity': 1, 'unit_price': 1, 'discount_amount': 2}, 'more than the line')):
            with self.assertRaisesMessage(ValidationError, message):
                compute_line(**kwargs)
        with self.assertRaisesMessage(ValidationError, 'more than the order value'):
            compute_document([{'quantity': 1, 'unit_price': 5}], header_discount_amount=6)
        with self.assertRaisesMessage(ValidationError, 'between 0 and 100'):
            compute_document([{'quantity': 1, 'unit_price': 5}], header_discount_percent=-1)
        self.assertEqual(compute_document([]).total, D('0'))


class ResolvePriceTests(SalesTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        w = cls.w
        cls.group = CustomerGroup.objects.create(company=w.company, code='GOV', name='Government')
        cls.customer = Customer.objects.create(company=w.company, customer_name='Roads Dept', customer_group=cls.group)
        cls.walk_in = Customer.objects.create(company=w.company, customer_name='Walk-in')
        cls.company_list = make_list(w, [(w.cement, '500'), (w.cement, '480', 100), (w.sand, '1200')])
        cls.group_list = make_list(w, [(w.cement, '470')], customer_group=cls.group, name='Gov')
        cls.customer_list = make_list(w, [(w.sand, '1100')], customer=cls.customer, name='Roads')

    def test_tiers_customer_then_group_then_company(self):
        w = self.w
        sand = resolve_price(w.company, self.customer, w.sand, quantity=5)
        self.assertEqual((sand.unit_price, sand.source, sand.price_list_code),
                         (D('1100.000'), 'customer', self.customer_list.code))
        self.assertEqual(resolve_price(w.company, self.customer, w.cement).source, 'group')
        walk_in = resolve_price(w.company, self.walk_in, w.cement, quantity=10)
        self.assertEqual((walk_in.unit_price, walk_in.source), (D('500.000'), 'company'))
        self.assertEqual(resolve_price(w.company, None, w.sand).source, 'company')

    def test_quantity_breaks(self):
        w = self.w
        self.assertEqual(resolve_price(w.company, self.walk_in, w.cement, quantity=99).unit_price, D('500.000'))
        result = resolve_price(w.company, self.walk_in, w.cement, quantity=100)
        self.assertEqual((result.unit_price, result.min_quantity), (D('480.000'), D('100.000')))

    def test_not_found_dates_kind_and_explicit(self):
        w = self.w
        self.assertFalse(resolve_price(w.company, None, w.pumping).found)
        self.assertFalse(resolve_price(w.company, None, w.cement, on_date=TODAY - timedelta(days=60)).found)
        self.assertFalse(resolve_price(w.company, None, w.cement, kind=PriceListKind.TRANSFER).found)
        transfer = make_list(w, [(w.cement, '420')], kind=PriceListKind.TRANSFER, name='Transfer')
        self.assertEqual(resolve_price(w.company, None, w.cement, kind=PriceListKind.TRANSFER).unit_price, D('420.000'))
        explicit = resolve_price(w.company, self.customer, w.cement, price_list=self.company_list)
        self.assertEqual((explicit.source, explicit.unit_price), ('explicit', D('500.000')))
        draft = make_list(w, [(w.cement, '1')], status=PriceListStatus.DRAFT)
        with self.assertRaisesMessage(ValidationError, 'not approved'):
            resolve_price(w.company, None, w.cement, price_list=draft)
        transfer.delete()

    def test_priority_and_unit_conversion(self):
        w = self.w
        from inventory_management.models import UnitOfMeasure
        bag = UnitOfMeasure.objects.create(company=w.company, name='Bag 50', symbol='bag')
        UoMConversion.objects.create(company=w.company, from_uom=bag, to_uom=w.uom, factor=D('50'))
        special = make_list(w, [(w.cement, '9')], priority=1, name='Promo')
        self.assertEqual(resolve_price(w.company, self.walk_in, w.cement).price_list_code, special.code)
        special.delete()
        # Priced per piece; asked per 50-piece bag.
        result = resolve_price(w.company, self.walk_in, w.cement, uom=bag, quantity=2)
        self.assertEqual(result.unit_price, D('480.000') * 50)  # 2 bags = 100 pcs hits the 100 break

    def test_superseded_version_prices_its_own_dates(self):
        w = self.w
        v1 = make_list(w, [(w.pumping, '300')], valid_from=TODAY - timedelta(days=20), name='Pumping')
        v2 = service.new_version(v1, w.employee, TODAY)
        v2.lines.update(unit_price=D('350'))
        v2.status = PriceListStatus.PENDING_APPROVAL
        v2.save()
        service.approve_price_list(v2, w.approver)
        v1.refresh_from_db()
        self.assertEqual((v1.status, v1.valid_to), (PriceListStatus.SUPERSEDED, TODAY - timedelta(days=1)))
        self.assertEqual(resolve_price(w.company, None, w.pumping).unit_price, D('350.000'))
        self.assertEqual(resolve_price(w.company, None, w.pumping, on_date=TODAY - timedelta(days=5)).unit_price,
                         D('300.000'))

    def test_other_company_list_is_refused(self):
        from tests.sales_management.base import build_inventory, build_world
        other = build_inventory(build_world('PR02', 'OTH'))
        foreign = make_list(other, [(other.cement, '1')])
        with self.assertRaisesMessage(ValidationError, 'another company'):
            resolve_price(self.w.company, None, self.w.cement, price_list=foreign)


class DiscountGateTests(SalesTestBase):

    def test_max_discount(self):
        w = self.w
        w.sales_config.max_discount_percent = D('10')
        w.sales_config.save()
        self.assertEqual(check_discount(w.company, 100, 10), D('10'))
        with self.assertRaisesMessage(ValidationError, 'above the 10.00%'):
            check_discount(w.company, 100, 11)
        self.assertEqual(check_discount(w.company, 100, 11, can_override=True), D('11'))
        with self.assertRaisesMessage(ValidationError, 'more than the amount'):
            check_discount(w.company, 10, 11, can_override=True)
        with self.assertRaisesMessage(ValidationError, 'negative'):
            check_discount(w.company, 10, -1)
        self.assertEqual(check_discount(w.company, 0, 0), D('0'))


class PriceListLifecycleTests(SalesTestBase):

    def test_submit_approve_reject_version_archive(self):
        w = self.w
        price_list = make_list(w, [(w.cement, '500')], status=PriceListStatus.DRAFT)
        empty = make_list(w, [], status=PriceListStatus.DRAFT)
        with self.assertRaisesMessage(ValidationError, 'at least one price'):
            service.submit_price_list(empty, w.employee)
        with patch(SUBMIT) as submit:
            service.submit_price_list(price_list, w.employee)
        submit.assert_called_once()
        price_list.refresh_from_db()
        self.assertEqual(price_list.status, PriceListStatus.PENDING_APPROVAL)
        with self.assertRaisesMessage(ValidationError, 'Only a draft or rejected'):
            service.submit_price_list(price_list, w.employee)

        handler = service.PriceListApprovalHandler
        with patch('sales.pricing.utils.price_list_service.rejection_of', return_value=(w.approver, 'Too low')):
            handler.post_rejection_logic(price_list.pk)
        price_list.refresh_from_db()
        self.assertEqual((price_list.status, price_list.rejection_reason), (PriceListStatus.REJECTED, 'Too low'))
        self.assertEqual(handler.get_main_status(price_list.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            handler.post_rejection_logic(price_list.pk)

        with patch(SUBMIT):
            service.submit_price_list(price_list, w.employee)
        with patch('sales.pricing.utils.price_list_service.final_approver', return_value=w.approver):
            handler.post_approval_logic(price_list.pk)
        price_list.refresh_from_db()
        self.assertEqual((price_list.status, price_list.approved_by), (PriceListStatus.APPROVED, w.approver))
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            service.approve_price_list(price_list)

        v2 = service.new_version(price_list, w.employee)
        self.assertEqual((v2.code, v2.version, v2.status, v2.lines.count()),
                         (price_list.code, 2, PriceListStatus.DRAFT, 1))
        with self.assertRaisesMessage(ValidationError, 'already exists'):
            service.new_version(price_list, w.employee)
        with self.assertRaisesMessage(ValidationError, 'approved (current)'):
            service.new_version(v2, w.employee)
        with self.assertRaisesMessage(ValidationError, 'start after'):
            other = make_list(w, [(w.sand, '1')], valid_from=TODAY)
            service.new_version(other, w.employee, TODAY)

        service.archive_price_list(price_list, w.employee)
        self.assertEqual(PriceList.objects.get(pk=price_list.pk).status, PriceListStatus.ARCHIVED)
        with self.assertRaisesMessage(ValidationError, 'Only an approved'):
            service.archive_price_list(v2, w.employee)

    def test_registered_for_approval(self):
        from analytics.approvals.service import MODULE_BY_MODEL
        from system_manager.signatory_layer.handler_registry import get_approval_handler
        self.assertIs(get_approval_handler('pricelist'), service.PriceListApprovalHandler)
        self.assertEqual(MODULE_BY_MODEL['pricelist'], 'Sales')


class PriceListAPITests(APIMixin, SalesTestBase):
    URL = '/api/sales/price-lists/'

    def _payload(self, **extra):
        w = self.w
        return {'company': str(w.company.pk), 'name': 'Retail', 'valid_from': str(TODAY),
                'lines': [{'item': str(w.cement.pk), 'unit_price': '510'},
                          {'item': str(w.cement.pk), 'unit_price': '490', 'min_quantity': '50'}], **extra}

    def test_crud_submit_and_resolve(self):
        w = self.w
        response = self.client.post(f'{self.URL}create/', self._payload(), format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        pk = data['id']
        self.assertEqual((data['status'], data['scope'], len(data['lines'])), ('DRAFT', 'company', 2))
        self.assertEqual(data['lines'][0]['uom'], str(w.cement.sale_uom_id))

        response = self.client.put(f'{self.URL}{pk}/update/', {'name': 'Retail BDT', 'lines': [
            {'item': str(w.cement.pk), 'unit_price': '505'}]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()['data']['lines']), 1)

        listing = self.client.get(f'{self.URL}fetch/', {'company': str(w.company.pk), 'search': 'Retail'}).json()
        self.assertEqual(listing['results'][0]['line_count'], 1)
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'live': 'true'}).json()['results'], [])

        with patch(SUBMIT):
            response = self.client.post(f'{self.URL}{pk}/submit-approval/')
        self.assertEqual(response.json()['data']['status'], 'PENDING_APPROVAL')
        response = self.client.put(f'{self.URL}{pk}/update/', {'name': 'X'}, format='json')
        self.assertContains(response, 'cannot be changed', status_code=400)
        self.assertContains(self.client.delete(f'{self.URL}{pk}/delete/'), 'Only a draft', status_code=400)

        service.approve_price_list(PriceList.objects.get(pk=pk), w.approver)
        resolved = self.client.get(f'{self.URL}resolve/', {
            'company': str(w.company.pk), 'item': str(w.cement.pk), 'quantity': '3', 'date': str(TODAY)}).json()
        self.assertEqual(resolved['data']['unit_price'], '505.000')
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'live': 'true'}).json()['results'][0]['id'], pk)

        response = self.client.post(f'{self.URL}{pk}/new-version/', {'valid_from': str(TODAY + timedelta(days=1))},
                                    format='json')
        self.assertEqual(response.status_code, 201, response.content)
        v2 = response.json()['data']
        self.assertEqual([v['version'] for v in v2['versions']], [2, 1])
        response = self.client.put(f'{self.URL}{v2["id"]}/update/', {'kind': 'TRANSFER'}, format='json')
        self.assertContains(response, 'Fixed for later versions', status_code=400)
        self.assertEqual(self.client.delete(f'{self.URL}{v2["id"]}/delete/').status_code, 200)

        self.assertEqual(self.client.post(f'{self.URL}{pk}/archive/').json()['data']['status'], 'ARCHIVED')
        self.assertEqual(self.client.get(f'{self.URL}{pk}/detail/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.URL}get-model-history/').status_code, 200)

    def test_validation(self):
        w = self.w
        group = CustomerGroup.objects.create(company=w.company, code='G', name='G')
        customer = Customer.objects.create(company=w.company, customer_name='C')
        cases = (
            ({'customer': str(customer.pk), 'customer_group': str(group.pk)}, 'not both'),
            ({'valid_to': str(TODAY - timedelta(days=1))}, 'before the start'),
            ({'lines': [{'item': str(w.cement.pk), 'unit_price': '1'}] * 2}, 'two prices'),
        )
        for extra, message in cases:
            self.assertContains(self.client.post(f'{self.URL}create/', self._payload(**extra), format='json'),
                                message, status_code=400)
        from tests.sales_management.base import build_inventory, build_world
        other = build_inventory(build_world('PR03', 'OT3'))
        foreign_line = {'lines': [{'item': str(other.cement.pk), 'unit_price': '1'}]}
        self.assertContains(self.client.post(f'{self.URL}create/', self._payload(**foreign_line), format='json'),
                            'another company', status_code=400)
        self.assertEqual(self.client.post(f'{self.URL}create/', {'name': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}not-a-uuid/detail/').status_code, 404)

    def test_lookups_items_and_errors(self):
        w = self.w
        data = self.client.get(f'{self.URL}lookups/', {'company': str(w.company.pk)}).json()['data']
        self.assertEqual({k['value'] for k in data['kinds']}, {'SALES', 'TRANSFER', 'INTERCOMPANY'})
        items = self.client.get(f'{self.URL}items/', {'company': str(w.company.pk), 'search': 'cem'}).json()['data']
        self.assertEqual([i['id'] for i in items], [str(w.cement.pk)])
        self.assertEqual(self.client.get(f'{self.URL}lookups/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}items/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}resolve/', {'company': str(w.company.pk)}).status_code, 400)
        for path in ('submit-approval', 'archive', 'new-version'):
            self.assertEqual(self.client.post(f'{self.URL}00000000-0000-0000-0000-000000000000/{path}/').status_code,
                             400)
        self.assertEqual(self.client.get(f'{self.URL}00000000-0000-0000-0000-000000000000/get-history/').status_code,
                         400)
        self.assertEqual(self.client.put(f'{self.URL}00000000-0000-0000-0000-000000000000/update/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.URL}fetch/', {'kind': 'NOPE', 'status': 'X'}).json()['results'], [])

    def test_permission_gate(self):
        self.check_permission.return_value = False
        self.assertEqual(self.client.get(f'{self.URL}fetch/').status_code, 403)
