"""Phase 7a edge cases: incomplete relations, non-IC documents through every hook, received-quantity guards."""
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.intercompany.utils import intercompany_service as ic
from accounting.intercompany.utils.intercompany_service import _fields, validate_relation
from sales.sales_order.models import SalesOrder

from tests.intercompany.base import D, IntercompanyTestBase, SO_APPROVER, SO_SUBMIT


class IncompleteRelationTests(IntercompanyTestBase):

    def test_missing_companies_and_fields(self):
        with self.assertRaisesMessage(ValidationError, 'Choose the selling and the buying company'):
            validate_relation({'company': self.s.company})
        with self.assertRaises(ValidationError) as ctx:
            validate_relation({'company': self.s.company, 'buyer_company': self.b.company})
        errors = ctx.exception.message_dict
        for field in ('seller_customer', 'due_from_account', 'buyer_vendor', 'due_to_account',
                      'receiving_warehouse', 'buyer_agent'):
            self.assertIn(field, errors)

    def test_customer_of_another_company_and_no_base_currency(self):
        from accounting.models import CompanyAccountingConfig
        from customer_management.models import Customer
        other = Customer.objects.create(company=self.b.company, customer_name='Elsewhere')
        with self.assertRaises(ValidationError) as ctx:
            validate_relation({**_fields(self.relation), 'seller_customer': other})
        self.assertIn('is not a Seller Co customer', str(ctx.exception))
        CompanyAccountingConfig.objects.filter(company=self.b.company).delete()
        with self.assertRaisesMessage(ValidationError, 'need a base currency'):
            validate_relation(_fields(self.relation))

    def test_warehouse_without_cost_center(self):
        from types import SimpleNamespace
        from inventory_management.warehouse_management.models import Warehouse
        warehouse = Warehouse.objects.create(code='IC02-NOCC', name='No CC', cost_center=self.b.cost_center)
        with patch('inventory_management.reports.base.domain.scope_to_company',
                   side_effect=lambda qs, company: qs):
            Warehouse.objects.filter(pk=warehouse.pk).update(cost_center=None)
            warehouse.refresh_from_db()
            with self.assertRaisesMessage(ValidationError, 'has no cost center'):
                validate_relation({**_fields(self.relation), 'receiving_warehouse': warehouse})


class GuardTests(IntercompanyTestBase):

    def test_order_currency_must_be_the_group_currency(self):
        from accounting.models import Currency
        usd = Currency.objects.create(company=self.s.company, code='USD', name='Dollar', symbol='$', precision=2)
        order = self.order()
        SalesOrder.objects.filter(pk=order.pk).update(currency=usd)
        with self.assertRaisesMessage(ValidationError, 'Inter-company orders are in BDT'):
            ic.validate_order(SalesOrder.objects.get(pk=order.pk))

    def test_amendments_cannot_undercut_or_drop_received_lines(self):
        from sales.sales_order.utils import sales_order_service as so
        s = self.s
        order = self.approve(self.order(lines=[
            {'item': s.cement, 'quantity': D('10'), 'unit_price': D('500')},
            {'item': s.sand, 'quantity': D('5'), 'unit_price': D('900')},
        ]))
        delivery = self.deliver(order, ['6', '5'])
        self.approve_grn(delivery.intercompany_link.grn)
        link = SalesOrder.objects.get(pk=order.pk).intercompany_link
        mapped = ic.map_lines(link.relation, list(order.lines.select_related('item', 'uom')))
        cement_line = order.lines.get(item=s.cement)
        cement_line.quantity = D('5')
        with self.assertRaisesMessage(ValidationError, 'the buyer has already received 6.000'):
            ic._sync_po(link, [(cement_line, *mapped[0][1:])])
        with self.assertRaisesMessage(ValidationError, 'has been received by the buyer and cannot be removed'):
            ic._sync_po(link, [mapped[0]])
        self.assertTrue(so)

    def test_delivery_line_missing_from_the_po_is_refused(self):
        from accounting.intercompany.models import IntercompanyLineLink
        order = self.approve(self.order())
        IntercompanyLineLink.objects.filter(order_link__sales_order=order).delete()
        with self.assertRaisesMessage(ValidationError, 'is not on the buyer purchase order'):
            self.deliver(order, ['2'])


class NonIntercompanyPassThroughTests(IntercompanyTestBase):

    def test_standard_documents_pass_every_hook_untouched(self):
        from customer_management.models import Customer
        from procurement.vendor_bill.models import VendorBill
        from sales.sales_invoice.utils import invoice_service as inv
        from sales.sales_order.utils import sales_order_service as so
        from sales.delivery.utils import delivery_service as ds
        s = self.s
        customer = Customer.objects.create(company=s.company, customer_name='Roads Dept', credit_limit=D('100000'))
        order = so.save_sales_order(SalesOrder(company=s.company), {
            'customer': customer, 'warehouse': s.warehouse,
            'lines': [{'item': s.cement, 'quantity': D('4'), 'unit_price': D('500')}]}, s.employee)
        with patch(SO_SUBMIT):
            so.submit_sales_order(order, s.employee)
        with patch(SO_APPROVER, return_value=s.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        order = SalesOrder.objects.get(pk=order.pk)
        self.assertIsNone(ic.on_order_approved(order))
        ic.on_order_ended(order, cancelled=True)
        delivery = self.deliver(order, ['4'])
        self.assertIsNone(ic.summary_for(delivery))
        self.assertIsNone(ic.on_delivery_reversed(delivery))
        invoice = self.invoice([delivery])
        self.assertIsNone(ic.summary_for(invoice))
        self.assertIsNone(ic.on_invoice_reversed(invoice))
        self.assertIsNone(ic.validate_invoice(invoice))
        self.assertIsNone(ic.summary_for(customer))
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        self.assertEqual(ic.on_grn_approved(GoodsReceiptNote(pk=__import__('uuid').uuid4())), [])
        fake_bill = VendorBill(purchase_order_id=None, supplier_id=self.vendor.pk)
        self.assertEqual(ic.payable_account(fake_bill, self.b.ap), self.b.ap)
        self.assertIsNone(ic.relation_for_customer(s.company, None))

    def test_try_mirror_bill_skips_finished_links_and_waits_for_every_grn(self):
        from accounting.intercompany.models import LinkStatus
        order = self.approve(self.order())
        first, second = self.deliver(order, ['4']), self.deliver(SalesOrder.objects.get(pk=order.pk), ['6'])
        self.approve_grn(first.intercompany_link.grn)
        invoice = self.invoice([first, second])
        link = invoice.intercompany_link
        self.assertEqual(link.status, LinkStatus.AWAITING_GRN)   # second GRN still draft
        self.approve_grn(second.intercompany_link.grn)
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.BILLED)
        self.assertEqual(sorted(l.billed_quantity for l in link.vendor_bill.line_items.all()), [D('4'), D('6')])
        self.assertIsNone(ic.try_mirror_bill(link))
        self.assertIsNone(ic.validate_invoice(type(invoice)(company=self.s.company, customer=self.customer)))


class FetchFilterTests(IntercompanyTestBase):

    def test_fetch_filters(self):
        from tests.intercompany.test_api import BASE, RelationAPITests
        api = RelationAPITests('test_fetch_detail_lookups')
        api.s, api.b, api.relation = self.s, self.b, self.relation
        api._outcome = None
        RelationAPITests.setUp(api)
        try:
            self.assertEqual(len(api.client.get(BASE + 'fetch/', {'is_active': 'false'}).json()['results']), 0)
            self.assertEqual(len(api.client.get(BASE + 'fetch/', {'company': self.b.company.pk}).json()['results']), 1)
            self.assertEqual(api.client.get(BASE + 'lookups/', {'seller': 'nope'}).status_code, 400)
            self.assertEqual(api.client.post(BASE + 'create/', {}, format='json').status_code, 400)
            self.assertEqual(api.client.get(f'{BASE}nope/links/').status_code, 400)
            self.assertEqual(api.client.get(f'{BASE}nope/get-history/').status_code, 400)
        finally:
            api.doCleanups()
