"""Phase 2: quotations (O-01), sales orders (O-02) and advances / proforma (O-03)."""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.tax_management.models import TaxCode, TaxType
from customer_management.models import Customer, CustomerAddress, CustomerType
from customer_management.utils.credit_service import customer_exposure
from customer_management.utils.customer_overview import customer_overview
from inventory_management.stock_management.models import StockReservation, WarehouseStockBalance
from sales.common.document_service import write_document
from sales.pricing.models import PriceListKind
from sales.quotation.models import LostReason, Quotation, QuotationStatus
from sales.quotation.utils import quotation_service as qs
from sales.sales_order.models import CreditStatus, Fulfilment, SalesOrder, SalesOrderStatus, SalesOrderType
from sales.sales_order.utils import sales_order_service as so
from sales.sales_setup.models import CreditCheckMode

from tests.sales_management.base import D, TODAY, APIMixin, SalesTestBase, stock_in
from tests.sales_management.test_pricing import make_list

QS_SUBMIT = 'sales.quotation.utils.quotation_service.submit_for_signatory'
SO_SUBMIT = 'sales.sales_order.utils.sales_order_service.submit_for_signatory'
SO_APPROVER = 'sales.sales_order.utils.sales_order_service.final_approver'


class OrderTestBase(SalesTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        w = cls.w
        cls.vat = TaxCode.objects.create(company=w.company, code='VAT15', name='VAT 15%',
                                         tax_type=TaxType.VAT_OUTPUT, rate=D('15'), gl_account=w.output_vat)
        cls.customer = Customer.objects.create(company=w.company, customer_name='Roads Dept',
                                               credit_limit=D('100000'), default_tax_code=cls.vat)
        cls.site = CustomerAddress.objects.create(customer=cls.customer, address_type='SITE', label='Site A',
                                                  address_line='Dhaka')
        cls.price_list = make_list(w, [(w.cement, '500'), (w.sand, '1000'), (w.pumping, '200')])
        stock_in(w, w.cement, 100, 400)

    def quotation(self, lines=None, **data):
        w = self.w
        data.setdefault('customer', self.customer)
        rows = lines or [{'item': w.cement, 'quantity': D('10')}, {'item': w.pumping, 'quantity': D('5')}]
        return qs.save_quotation(Quotation(company=w.company), {**data, 'lines': rows}, w.employee)

    def approved_quotation(self, **data):
        quotation = self.quotation(**data)
        with patch(QS_SUBMIT):
            qs.submit_quotation(quotation, self.w.employee)
        with patch('sales.quotation.utils.quotation_service.final_approver', return_value=self.w.approver):
            qs.QuotationApprovalHandler.post_approval_logic(quotation.pk)
        return Quotation.objects.get(pk=quotation.pk)

    def order(self, lines=None, **data):
        w = self.w
        data.setdefault('customer', self.customer)
        data.setdefault('warehouse', w.warehouse)
        rows = lines or [{'item': w.cement, 'quantity': D('10')}]
        return so.save_sales_order(SalesOrder(company=w.company), {**data, 'lines': rows}, w.employee)

    def approve(self, order, can_override_credit=False):
        with patch(SO_SUBMIT):
            order = so.submit_sales_order(order, self.w.employee, can_override_credit)
        if order.status == SalesOrderStatus.PENDING_APPROVAL:
            with patch(SO_APPROVER, return_value=self.w.approver):
                so.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        return SalesOrder.objects.get(pk=order.pk)


class QuotationTests(OrderTestBase):

    def test_prices_vat_and_totals(self):
        quotation = self.quotation(header_discount_percent=D('10'))
        cement, pumping = quotation.lines.order_by('line_no')
        self.assertEqual((cement.unit_price, cement.price_source, cement.tax_rate), (D('500'), 'company', D('15')))
        self.assertEqual(cement.gross_amount, D('5000'))
        # 10% order discount spread over 5000 + 1000; VAT on the rest.
        self.assertEqual((quotation.net_amount, quotation.tax_amount, quotation.grand_total),
                         (D('5400'), D('810'), D('6210')))
        self.assertEqual(quotation.valid_until, TODAY + timedelta(days=30))
        self.assertTrue(quotation.quotation_no.startswith('SLS-QTN-'))

    def test_validation(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'No price list prices'):
            self.quotation(lines=[{'item': w.concrete, 'quantity': 1}])
        with self.assertRaisesMessage(ValidationError, 'Enter a quantity'):
            self.quotation(lines=[{'item': w.cement, 'quantity': 0}])
        with self.assertRaisesMessage(ValidationError, 'before the quotation date'):
            self.quotation(valid_until=TODAY - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            qs.save_quotation(Quotation(company=w.company), {'customer': self.customer}, w.employee)
        w.sales_config.max_discount_percent = D('5')
        w.sales_config.save()
        with self.assertRaisesMessage(ValidationError, 'above the 5.00%'):
            self.quotation(lines=[{'item': w.cement, 'quantity': 1, 'discount_percent': 6}])
        with self.assertRaisesMessage(ValidationError, 'The order discount'):
            self.quotation(header_discount_percent=D('6'))
        other_vat = TaxCode.objects.create(company=w.company, code='AIT', name='AIT', tax_type=TaxType.AIT_RECEIVABLE,
                                           rate=D('2'))
        with self.assertRaisesMessage(ValidationError, 'not an output VAT code'):
            self.quotation(lines=[{'item': w.cement, 'quantity': 1, 'tax_code': other_vat}])
        inactive = Customer.objects.create(company=w.company, customer_name='Gone', is_active=False)
        with self.assertRaisesMessage(ValidationError, 'inactive'):
            self.quotation(customer=inactive)
        stranger = Customer.objects.create(company=w.company, customer_name='Stranger')
        with self.assertRaisesMessage(ValidationError, "not one of"):
            self.quotation(ship_to=self.site, customer=stranger)

    def test_edit_keeps_lines_and_reprices_totals(self):
        w = self.w
        quotation = self.quotation()
        qs.save_quotation(quotation, {'header_discount_amount': D('600')}, w.employee)
        quotation.refresh_from_db()
        self.assertEqual((quotation.lines.count(), quotation.discount_amount), (2, D('600')))
        line = quotation.lines.first()
        qs.save_quotation(quotation, {'lines': [{'id': line.pk, 'item': w.cement, 'quantity': D('2'),
                                                 'unit_price': D('450')}]}, w.employee)
        self.assertEqual(list(quotation.lines.values_list('quantity', 'price_source')), [(D('2'), 'manual')])
        qs.save_quotation(quotation, {'lines': [{'item': w.cement, 'quantity': D('2'), 'unit_price': D('500')}]},
                          w.employee)
        self.assertEqual(quotation.lines.get().price_source, 'company')  # typed list price is still the list's
        with self.assertRaisesMessage(ValidationError, 'does not belong'):
            qs.save_quotation(quotation, {'lines': [{'id': '00000000-0000-0000-0000-000000000001',
                                                     'item': w.cement, 'quantity': 10}]}, w.employee)

    def test_lifecycle(self):
        w = self.w
        quotation = self.approved_quotation()
        self.assertEqual((quotation.status, quotation.approved_by), (QuotationStatus.APPROVED, w.approver))
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            qs.save_quotation(quotation, {'notes': 'x'}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only a draft or rejected'):
            qs.submit_quotation(quotation, w.employee)
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            qs.QuotationApprovalHandler.post_approval_logic(quotation.pk)

        revision = qs.revise_quotation(quotation, w.employee)
        quotation.refresh_from_db()
        self.assertEqual((quotation.status, revision.revision, revision.quotation_no, revision.grand_total),
                         (QuotationStatus.REVISED, 1, quotation.quotation_no, quotation.grand_total))
        self.assertTrue(revision.display_no.endswith('-R1'))

        with patch(QS_SUBMIT):
            qs.submit_quotation(revision, w.employee)
        with patch('sales.quotation.utils.quotation_service.rejection_of', return_value=(w.approver, 'Too cheap')):
            qs.QuotationApprovalHandler.post_rejection_logic(revision.pk)
        revision.refresh_from_db()
        self.assertEqual((revision.status, revision.rejection_reason), (QuotationStatus.REJECTED, 'Too cheap'))
        self.assertEqual(qs.QuotationApprovalHandler.get_main_status(revision.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            qs.QuotationApprovalHandler.post_rejection_logic(revision.pk)

        with self.assertRaisesMessage(ValidationError, 'Choose why'):
            qs.mark_lost(revision, w.employee, 'NOPE')
        qs.mark_lost(revision, w.employee, LostReason.PRICE, 'Competitor at 450')
        self.assertEqual(revision.status, QuotationStatus.LOST)
        with self.assertRaisesMessage(ValidationError, 'already lost'):
            qs.mark_lost(revision, w.employee, LostReason.PRICE)
        with self.assertRaisesMessage(ValidationError, 'cannot be cancelled'):
            qs.cancel_quotation(revision, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only an approved'):
            qs.revise_quotation(quotation, w.employee)

        draft = self.quotation()
        qs.cancel_quotation(draft, w.employee)
        self.assertEqual(draft.status, QuotationStatus.CANCELLED)
        pending = self.quotation()
        with patch(QS_SUBMIT):
            qs.submit_quotation(pending, w.employee)
        with self.assertRaisesMessage(ValidationError, 'with its approvers'):
            qs.cancel_quotation(Quotation.objects.get(pk=pending.pk), w.employee)

    def test_expired_and_empty_cannot_be_submitted(self):
        w = self.w
        quotation = self.quotation()
        Quotation.objects.filter(pk=quotation.pk).update(valid_until=TODAY - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, 'already expired'):
            qs.submit_quotation(quotation, w.employee)
        Quotation.objects.filter(pk=quotation.pk).update(valid_until=TODAY)
        quotation.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'Add at least one line'):
            qs.submit_quotation(quotation, w.employee)


class ConversionTests(OrderTestBase):

    def test_partial_then_full_conversion_and_cancel_reopens(self):
        w = self.w
        quotation = self.approved_quotation(header_discount_amount=D('600'))
        cement = quotation.lines.get(item=w.cement)
        first = so.create_from_quotation(quotation, w.employee, [{'line': cement.pk, 'quantity': '4'}],
                                         {'warehouse': w.warehouse})
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.PARTIALLY_CONVERTED)
        line = first.lines.get()
        self.assertEqual((line.quantity, line.unit_price, line.quotation_line, line.warehouse),
                         (D('4'), D('500'), cement, w.warehouse))
        # 600 of 6000 = 10% carried as a percentage.
        self.assertEqual(first.header_discount_percent, D('10'))
        with self.assertRaisesMessage(ValidationError, 'only 6.000 is left'):
            so.create_from_quotation(quotation, w.employee, [{'line': cement.pk, 'quantity': '7'}])
        with self.assertRaisesMessage(ValidationError, 'not on this quotation'):
            so.create_from_quotation(quotation, w.employee, [{'line': self.site.pk}])

        rest = so.create_from_quotation(quotation, w.employee)
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.CONVERTED)
        self.assertEqual(rest.lines.count(), 2)
        with self.assertRaisesMessage(ValidationError, 'Only an approved'):
            so.create_from_quotation(quotation, w.employee)
        with self.assertRaisesMessage(ValidationError, 'already on a sales order'):
            qs.revise_quotation(quotation, w.employee)
        with self.assertRaisesMessage(ValidationError, 'has been ordered'):
            qs.mark_lost(self._approved_copy(quotation), w.employee, LostReason.PRICE)

        so.cancel_order(rest, w.employee, 'Customer changed mind')
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.PARTIALLY_CONVERTED)
        so.cancel_order(first, w.employee, 'Again')
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.APPROVED)

    def _approved_copy(self, quotation):
        quotation.status = QuotationStatus.APPROVED
        return quotation

    def test_expired_quotation_is_not_converted(self):
        quotation = self.approved_quotation()
        Quotation.objects.filter(pk=quotation.pk).update(valid_until=TODAY - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, 'expired'):
            so.create_from_quotation(Quotation.objects.get(pk=quotation.pk), self.w.employee)


class SalesOrderTests(OrderTestBase):

    def test_approval_reserves_available_stock(self):
        w = self.w
        order = self.order(lines=[{'item': w.cement, 'quantity': D('120')}, {'item': w.pumping, 'quantity': D('3')}])
        self.assertEqual(order.status, SalesOrderStatus.DRAFT)
        w.sales_config.credit_check_mode = CreditCheckMode.NONE
        w.sales_config.save()
        order = self.approve(order)
        self.assertEqual((order.status, order.approved_by), (SalesOrderStatus.APPROVED, w.approver))
        cement = order.lines.get(item=w.cement)
        self.assertEqual(cement.reserved_quantity, D('100'))  # only 100 on hand
        balance = WarehouseStockBalance.objects.get(item=w.cement, warehouse=w.warehouse, stock_status='AVAILABLE')
        self.assertEqual(balance.reserved_quantity, D('100'))
        shortage = {row['item']: row for row in so.availability(order)}
        self.assertEqual((shortage['Cement']['shortage'], shortage['Pumping Service']['available_to_promise']),
                         (D('20'), None))
        self.assertEqual(so.SalesOrderApprovalHandler.get_main_status(order.pk), 'approved')

        so.close_order(order, w.employee, 'Short supply')
        balance.refresh_from_db()
        cement.refresh_from_db()
        self.assertEqual((balance.reserved_quantity, cement.reserved_quantity, cement.closed_quantity),
                         (D('0'), D('0'), D('120')))
        self.assertEqual(StockReservation.objects.filter(status='RELEASED').count(), 1)

    def test_credit_hold_release_and_warn(self):
        w = self.w
        big = self.order(lines=[{'item': w.cement, 'quantity': D('200')}])  # 115,000 incl. VAT > 100,000
        with patch(SO_SUBMIT) as submit:
            held = so.submit_sales_order(big, w.employee)
        submit.assert_not_called()
        self.assertEqual((held.status, held.credit_status), (SalesOrderStatus.CREDIT_HOLD, CreditStatus.BLOCKED))
        self.assertIn('exceed the credit limit', held.credit_message)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            so.release_credit(held, w.employee, ' ')
        with patch(SO_SUBMIT) as submit:
            released = so.release_credit(held, w.employee, 'Director approved')
        submit.assert_called_once()
        self.assertEqual((released.status, released.credit_status, released.credit_released_amount),
                         (SalesOrderStatus.PENDING_APPROVAL, CreditStatus.RELEASED, D('115000')))
        with self.assertRaisesMessage(ValidationError, 'Only an order on credit hold'):
            so.release_credit(released, w.employee, 'x')

        # Open orders count against the limit: the next one is over too.
        exposure = customer_exposure(self.customer)
        self.assertEqual({p['key']: p['amount'] for p in exposure['parts']}['open_orders'], D('115000.00'))
        override = self.order(lines=[{'item': w.cement, 'quantity': D('1')}])
        with patch(SO_SUBMIT):
            override = so.submit_sales_order(override, w.employee, can_override_credit=True)
        self.assertEqual((override.status, override.credit_status), (SalesOrderStatus.PENDING_APPROVAL,
                                                                     CreditStatus.RELEASED))

        w.sales_config.credit_check_mode = CreditCheckMode.WARN
        w.sales_config.save()
        warned = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('1')}]))
        self.assertEqual(warned.credit_status, CreditStatus.WARNED)

    def test_editing_a_held_order_clears_the_hold(self):
        w = self.w
        held = so.submit_sales_order(self.order(lines=[{'item': w.cement, 'quantity': D('200')}]), w.employee)
        so.save_sales_order(held, {'lines': [{'item': w.cement, 'quantity': D('5')}]}, w.employee)
        self.assertEqual((held.status, held.credit_status), (SalesOrderStatus.DRAFT, CreditStatus.NOT_CHECKED))
        self.assertEqual(self.approve(held).credit_status, CreditStatus.PASSED)

    def test_types(self):
        w = self.w
        with self.assertRaisesMessage(ValidationError, 'Choose the project'):
            self.order(order_type=SalesOrderType.INTERNAL_PROJECT)
        with self.assertRaisesMessage(ValidationError, 'sister-company'):
            self.order(order_type=SalesOrderType.INTERCOMPANY)
        with self.assertRaisesMessage(ValidationError, 'service lines only'):
            self.order(order_type=SalesOrderType.SERVICE)
        with self.assertRaisesMessage(ValidationError, 'last date for call-offs'):
            self.order(order_type=SalesOrderType.BLANKET)
        with self.assertRaisesMessage(ValidationError, 'before the order date'):
            self.order(order_type=SalesOrderType.BLANKET, valid_until=TODAY - timedelta(days=1))
        service = self.order(order_type=SalesOrderType.SERVICE, lines=[{'item': w.pumping, 'quantity': 2}])
        self.assertIsNone(service.lines.get().warehouse)

        from project_management.models import Project
        project = Project.objects.create(project_code='PRJ-SO-1', project_name='Bridge')
        make_list(w, [(w.cement, '410')], kind=PriceListKind.TRANSFER, name='Transfer')
        internal = self.order(order_type=SalesOrderType.INTERNAL_PROJECT, project=project)
        self.assertEqual(internal.lines.get().unit_price, D('410'))  # memo transfer price
        internal = self.approve(internal)
        self.assertEqual(internal.credit_status, CreditStatus.NOT_REQUIRED)
        with self.assertRaisesMessage(ValidationError, 'no proforma'):
            so.proforma(internal)

        sister = Customer.objects.create(company=w.company, customer_name='Sister Co',
                                         customer_type=CustomerType.INTERCOMPANY)
        make_list(w, [(w.cement, '450')], kind=PriceListKind.INTERCOMPANY, name='IC')
        ic = self.order(order_type=SalesOrderType.INTERCOMPANY, customer=sister)
        self.assertEqual(ic.lines.get().unit_price, D('450'))

    def test_amend_with_and_without_reapproval(self):
        w = self.w
        order = self.approve(self.order(lines=[{'item': w.cement, 'quantity': D('10')}]))
        line = order.lines.get()
        self.assertEqual(line.reserved_quantity, D('10'))
        # Smaller: applied at once, reservation follows.
        order = so.save_sales_order(order, {'lines': [{'id': line.pk, 'item': w.cement, 'quantity': D('6')}]},
                                    w.employee)
        line.refresh_from_db()
        self.assertEqual((order.status, order.amendment_no, line.reserved_quantity),
                         (SalesOrderStatus.APPROVED, 1, D('6')))
        from project_management.models import Project
        project = Project.objects.create(project_code='PRJ-SO-3', project_name='Flyover')
        for fixed, value in (('customer', None), ('project', project)):
            with self.assertRaisesMessage(ValidationError, 'Cannot change on an approved order'):
                so.save_sales_order(order, {fixed: value}, w.employee)
        # Larger: back to the approvers, reservation released until approved again.
        with patch(SO_SUBMIT) as submit:
            order = so.save_sales_order(order, {'lines': [{'id': line.pk, 'item': w.cement, 'quantity': D('8')}]},
                                        w.employee)
        submit.assert_called_once()
        line.refresh_from_db()
        self.assertEqual((order.status, order.amendment_no, line.reserved_quantity),
                         (SalesOrderStatus.PENDING_APPROVAL, 2, D('0')))
        with patch(SO_APPROVER, return_value=w.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        line.refresh_from_db()
        self.assertEqual(line.reserved_quantity, D('8'))

        # Delivered quantity (Phase 3) protects the line.
        order.refresh_from_db()
        line.delivered_quantity = D('3')
        line.save()
        with self.assertRaisesMessage(ValidationError, 'already delivered'):
            so.save_sales_order(order, {'lines': [{'id': line.pk, 'item': w.cement, 'quantity': D('2')}]},
                                w.employee)
        with self.assertRaisesMessage(ValidationError, 'cannot be removed'):
            so.save_sales_order(order, {'lines': [{'item': w.sand, 'quantity': D('1')}]}, w.employee)
        order.refresh_from_db()
        self.assertEqual(so.progress_status(order), SalesOrderStatus.PARTIALLY_DELIVERED)
        with self.assertRaisesMessage(ValidationError, 'Close it instead'):
            so.cancel_order(order, w.employee, 'x')

    def test_rejection_hold_and_guards(self):
        w = self.w
        order = self.order()
        with self.assertRaisesMessage(ValidationError, 'Only an open order'):
            so.hold_order(order, w.employee, 'x')
        with patch(SO_SUBMIT):
            order = so.submit_sales_order(order, w.employee)
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            so.save_sales_order(order, {'notes': 'x'}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'with its approvers'):
            so.cancel_order(order, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'Only a draft, rejected or held'):
            so.submit_sales_order(order, w.employee)
        with patch('sales.sales_order.utils.sales_order_service.rejection_of', return_value=(w.approver, 'No')):
            so.SalesOrderApprovalHandler.post_rejection_logic(order.pk)
        order.refresh_from_db()
        self.assertEqual((order.status, order.rejection_reason), (SalesOrderStatus.REJECTED, 'No'))
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            so.SalesOrderApprovalHandler.post_rejection_logic(order.pk)
        with self.assertRaisesMessage(ValidationError, 'not pending'):
            so.approve_sales_order(order)

        order = self.approve(order)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            so.hold_order(order, w.employee, '')
        order = so.hold_order(order, w.employee, 'Site not ready')
        self.assertEqual(order.status, SalesOrderStatus.ON_HOLD)
        with self.assertRaisesMessage(ValidationError, 'Only an open order'):
            so.hold_order(order, w.employee, 'again')
        order = so.unhold_order(order, w.employee)
        self.assertEqual((order.status, order.hold_reason), (SalesOrderStatus.APPROVED, ''))
        with self.assertRaisesMessage(ValidationError, 'not on hold'):
            so.unhold_order(order, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            so.close_order(order, w.employee, '')
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            so.cancel_order(order, w.employee, '')
        order = so.cancel_order(order, w.employee, 'Dropped')
        with self.assertRaisesMessage(ValidationError, 'cannot be cancelled'):
            so.cancel_order(order, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'Only an open order'):
            so.close_order(order, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'cannot be amended'):
            so.amend_sales_order(order, {}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            so.save_sales_order(order, {}, w.employee)
        empty = self.order()
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'Add at least one line'):
            so.submit_sales_order(empty, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Choose the customer'):
            so.save_sales_order(SalesOrder(company=w.company), {'lines': []}, w.employee)

    def test_project_owned_warehouse_counts_as_the_company_s(self):
        from inventory_management.warehouse_management.models import Warehouse
        from project_management.models import Project, ProjectType
        project = Project.objects.create(project_code='PRJ-WH-1', project_name='Depot',
                                         project_type=ProjectType.objects.create(company=self.w.company, type_name='Roads'))
        depot = Warehouse.objects.create(code='SLS-DEP', name='Project Depot', project=project)
        self.assertIn(depot, so.company_warehouses(self.w.company))
        self.assertEqual(self.order(warehouse=depot).warehouse, depot)

    def test_foreign_warehouse_is_refused(self):
        from tests.sales_management.base import build_inventory, build_world
        other = build_inventory(build_world('SO02', 'OTS'))
        with self.assertRaisesMessage(ValidationError, 'belongs to another company'):
            self.order(warehouse=other.warehouse)
        with self.assertRaisesMessage(ValidationError, 'belongs to another company'):
            self.order(lines=[{'item': self.w.cement, 'quantity': 1, 'warehouse': other.warehouse}])

    def test_blanket_call_offs(self):
        w = self.w
        blanket = self.order(order_type=SalesOrderType.BLANKET, valid_until=TODAY + timedelta(days=90),
                             lines=[{'item': w.cement, 'quantity': D('50')}])
        with self.assertRaisesMessage(ValidationError, 'not open for call-offs'):
            so.create_call_off(blanket, w.employee)
        blanket = self.approve(blanket)
        self.assertEqual((blanket.credit_status, blanket.lines.get().reserved_quantity),
                         (CreditStatus.NOT_REQUIRED, D('0')))
        self.assertEqual(so.availability(blanket)[0]['shortage'], D('0'))  # call-offs reserve, not the blanket
        line = blanket.lines.get()
        call_off = so.create_call_off(blanket, w.employee, [{'line': line.pk, 'quantity': '20'}])
        self.assertEqual((call_off.blanket_order, call_off.order_type, call_off.lines.get().unit_price),
                         (blanket, SalesOrderType.STANDARD, D('500')))
        self.assertEqual(so.blanket_remaining(line), D('30'))
        call_off = self.approve(call_off)
        self.assertEqual(call_off.lines.get().reserved_quantity, D('20'))
        with self.assertRaisesMessage(ValidationError, 'only 30.000 is left'):
            so.create_call_off(blanket, w.employee, [{'line': line.pk, 'quantity': '31'}])
        with self.assertRaisesMessage(ValidationError, 'Close it instead'):
            so.cancel_order(blanket, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'blanket orders only'):
            so.create_call_off(call_off, w.employee)

        # A call-off amended past what the blanket has left is refused at submit.
        second = so.create_call_off(blanket, w.employee, [{'line': line.pk, 'quantity': '30'}])
        second.lines.update(quantity=D('31'))
        with self.assertRaisesMessage(ValidationError, 'exceeds what is left'):
            so.submit_sales_order(second, w.employee)
        SalesOrder.objects.filter(pk=blanket.pk).update(valid_until=TODAY - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, 'ended on'):
            so.submit_sales_order(second, w.employee)
        with self.assertRaisesMessage(ValidationError, 'ended on'):
            so.create_call_off(SalesOrder.objects.get(pk=blanket.pk), w.employee)
        SalesOrder.objects.filter(pk=blanket.pk).update(status=SalesOrderStatus.ON_HOLD)
        with self.assertRaisesMessage(ValidationError, 'not open for call-offs'):
            so.submit_sales_order(second, w.employee)

    def test_customer_360_sections(self):
        self.order()
        self.quotation()
        sections = {s['key']: s for s in customer_overview(self.customer)['sections']}
        self.assertEqual(len(sections['sales_orders']['rows']), 1)
        self.assertEqual(len(sections['quotations']['rows']), 1)

    def test_write_document_requires_lines_on_create(self):
        with self.assertRaisesMessage(ValidationError, 'Add at least one line'):
            write_document(SalesOrder(company=self.w.company), {'customer': self.customer,
                                                                 'document_date': TODAY}, self.w.employee)


class AdvanceTests(OrderTestBase):

    def receipt(self, amount='20000', receipt_type='ADVANCE', status='POSTED', customer=None):
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.receipt_management.models import Receipt
        from customer_management.utils.customer_ledger import customer_entity
        w = self.w
        bank = getattr(self, '_bank', None)
        if bank is None:
            bank = self._bank = BankAccount.objects.create(
                bank=Bank.objects.create(company=w.company, name='Trust Bank', short_name='TB', created_by=w.employee),
                company=w.company, tagged_ledger_account=w.bank, currency=w.currency, branch_name='Gulshan',
                account_number='0210', address='Dhaka', city='Dhaka', zip_code='1212', created_by=w.employee)
        return Receipt.objects.create(
            company=w.company, receipt_type=receipt_type, receipt_date=TODAY, bank_account=bank, amount=D(amount),
            currency=w.currency, status=status,
            payer_subsidiary_entity=customer_entity(customer or self.customer))

    def test_link_unlink_and_proforma(self):
        w = self.w
        order = self.order(advance_percent=D('30'))
        receipt = self.receipt()
        link = so.link_advance(order, receipt, '1000', w.employee)
        self.assertEqual(so.receipt_available(receipt), D('19000'))
        other = self.order()
        with self.assertRaisesMessage(ValidationError, 'Only 19,000.00'):
            so.link_advance(other, receipt, '19001', w.employee)
        so.link_advance(other, receipt, None, w.employee)  # the rest
        self.assertEqual(so.receipt_available(receipt), D('0'))

        data = so.proforma(order)
        self.assertEqual(data['totals']['total'], D('5750'))
        self.assertEqual(data['advance'], {'requested': D('1725.00'), 'linked': D('1000'), 'still_due': D('725.00'),
                                           'adjusted': D('0')})
        with self.assertRaisesMessage(ValidationError, 'Unlink the advance'):
            so.cancel_order(order, w.employee, 'x')
        link.adjusted_amount = D('1')
        link.save()
        with self.assertRaisesMessage(ValidationError, 'adjusted against an invoice'):
            so.unlink_advance(order, link.pk)
        link.adjusted_amount = D('0')
        link.save()
        so.unlink_advance(order, link.pk)
        with self.assertRaisesMessage(ValidationError, 'not linked'):
            so.unlink_advance(order, link.pk)

    def test_link_guards(self):
        w = self.w
        order = self.order()
        cases = (
            (self.receipt(receipt_type='CUSTOMER'), 'not an advance receipt'),
            (self.receipt(status='DRAFT'), 'only an approved or posted'),
            (self.receipt(customer=Customer.objects.create(company=w.company, customer_name='X')), 'not received from'),
        )
        for receipt, message in cases:
            with self.assertRaisesMessage(ValidationError, message):
                so.link_advance(order, receipt, '1', w.employee)
        from project_management.models import Project
        make_list(w, [(w.cement, '410')], kind=PriceListKind.TRANSFER, name='Transfer')
        internal = self.order(order_type=SalesOrderType.INTERNAL_PROJECT,
                              project=Project.objects.create(project_code='PRJ-SO-2', project_name='Road'))
        with self.assertRaisesMessage(ValidationError, 'takes no advance'):
            so.link_advance(internal, self.receipt(), '1', w.employee)
        order = so.cancel_order(order, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'closed or cancelled'):
            so.link_advance(order, self.receipt(), '1', w.employee)
        from tests.sales_management.base import build_world
        foreign = build_world('SO03', 'OTA')
        receipt = self.receipt()
        receipt.company = foreign.company
        with self.assertRaisesMessage(ValidationError, 'another company'):
            so.link_advance(self.order(), receipt, '1', w.employee)


class OrderAPITests(APIMixin, OrderTestBase):
    Q = '/api/sales/quotations/'
    S = '/api/sales/sales-orders/'

    def _quotation_payload(self, **extra):
        w = self.w
        return {'company': str(w.company.pk), 'customer': str(self.customer.pk),
                'lines': [{'item': str(w.cement.pk), 'quantity': '10'}], **extra}

    def test_quotation_api(self):
        w = self.w
        response = self.client.post(f'{self.Q}create/', self._quotation_payload(valid_until=None), format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()['data']
        self.assertEqual(data['valid_until'], str(TODAY + timedelta(days=30)))
        pk = data['id']
        self.assertEqual((data['grand_total'], data['lines'][0]['unit_price']), ('5750.000', '500.000'))
        response = self.client.put(f'{self.Q}{pk}/update/', {'header_discount_percent': '10'}, format='json')
        self.assertEqual(response.json()['data']['net_amount'], '4500.000')
        self.assertEqual(self.client.get(f'{self.Q}fetch/', {'search': data['quotation_no'][:8]}).json()['results'][0]
                         ['id'], pk)
        self.assertEqual(self.client.get(f'{self.Q}lookups/', {'company': str(w.company.pk)}).json()['data']
                         ['can_override_discount'], True)
        with patch(QS_SUBMIT):
            self.assertEqual(self.client.post(f'{self.Q}{pk}/submit-approval/').json()['data']['status'],
                             'PENDING_APPROVAL')
        with patch('sales.quotation.utils.quotation_service.final_approver', return_value=w.approver):
            qs.QuotationApprovalHandler.post_approval_logic(pk)
        self.assertEqual(self.client.get(f'{self.Q}fetch/', {'open': 'true'}).json()['results'][0]['id'], pk)

        response = self.client.post(f'{self.S}from-quotation/', {
            'quotation': pk, 'warehouse': str(w.warehouse.pk), 'requested_date': str(TODAY)}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        detail = self.client.get(f'{self.Q}{pk}/detail/').json()['data']
        self.assertEqual((detail['status'], len(detail['sales_orders'])), ('CONVERTED', 1))
        self.assertContains(self.client.post(f'{self.Q}{pk}/revise/'), 'already on a sales order', status_code=400)

        draft = self.client.post(f'{self.Q}create/', self._quotation_payload(), format='json').json()['data']['id']
        self.assertEqual(self.client.post(f'{self.Q}{draft}/mark-lost/', {'reason': 'PRICE'}, format='json')
                         .json()['data']['status'], 'LOST')
        self.assertEqual(self.client.post(f'{self.Q}{draft}/revise/').status_code, 201)
        another = self.client.post(f'{self.Q}create/', self._quotation_payload(), format='json').json()['data']['id']
        self.assertEqual(self.client.post(f'{self.Q}{another}/cancel/').json()['data']['status'], 'CANCELLED')
        third = self.client.post(f'{self.Q}create/', self._quotation_payload(), format='json').json()['data']['id']
        self.assertEqual(self.client.delete(f'{self.Q}{third}/delete/').status_code, 200)
        self.assertContains(self.client.delete(f'{self.Q}{pk}/delete/'), 'Only a draft', status_code=400)
        self.assertEqual(self.client.get(f'{self.Q}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.Q}get-model-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.Q}bad/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.Q}bad/get-history/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.Q}lookups/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.Q}fetch/', {'date_from': 'nope'}).status_code, 400)
        self.assertContains(self.client.post(f'{self.Q}create/', {'company': str(w.company.pk)}, format='json'),
                            'customer', status_code=400)

    def test_sales_order_api(self):
        w = self.w
        payload = {'company': str(w.company.pk), 'customer': str(self.customer.pk), 'warehouse': str(w.warehouse.pk),
                   'advance_percent': '10', 'lines': [{'item': str(w.cement.pk), 'quantity': '200', 'fulfilment': None}]}
        response = self.client.post(f'{self.S}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        pk = response.json()['data']['id']
        self.assertEqual(response.json()['data']['lines'][0]['warehouse'], str(w.warehouse.pk))

        # Over the limit; with the override permission granted the submit goes straight through, so deny it.
        with patch('sales.common.views.has_permission', side_effect=lambda u, f, a: a != 'override-credit'):
            response = self.client.post(f'{self.S}{pk}/submit-approval/')
        self.assertEqual(response.json()['data']['status'], 'CREDIT_HOLD')
        self.assertIn('credit hold', response.json()['message'])
        credit = self.client.get(f'{self.S}{pk}/credit/').json()['data']
        self.assertEqual(credit['this_order'], 115000.0)
        with patch(SO_SUBMIT):
            response = self.client.post(f'{self.S}{pk}/release-credit/', {'reason': 'OK by MD'}, format='json')
        self.assertEqual(response.json()['data']['credit_status'], 'RELEASED', response.content)
        with patch(SO_APPROVER, return_value=w.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(pk)

        self.assertEqual(self.client.get(f'{self.S}{pk}/availability/').json()['data'][0]['shortage'], 100.0)
        self.assertEqual(self.client.get(f'{self.S}{pk}/proforma/').json()['data']['advance']['requested'], 11500.0)
        for path, body, status in (('hold', {'reason': 'Rain'}, 'ON_HOLD'), ('unhold', {}, 'APPROVED')):
            self.assertEqual(self.client.post(f'{self.S}{pk}/{path}/', body, format='json').json()['data']['status'],
                             status)

        receipt = AdvanceTests.receipt(self)
        self.assertEqual(self.client.get(f'{self.S}{pk}/advance-receipts/').json()['data'][0]['available'], 20000.0)
        response = self.client.post(f'{self.S}{pk}/link-advance/', {'receipt': str(receipt.pk), 'amount': '5000'},
                                    format='json')
        link = response.json()['data']['advances'][0]['id']
        self.assertContains(self.client.post(f'{self.S}{pk}/link-advance/', {'receipt': str(self.customer.pk)},
                                             format='json'), 'Choose an advance receipt', status_code=400)
        self.assertEqual(self.client.post(f'{self.S}{pk}/unlink-advance/', {'link': link}, format='json')
                         .json()['data']['advances'], [])

        line = self.client.get(f'{self.S}{pk}/detail/').json()['data']['lines'][0]
        response = self.client.put(f'{self.S}{pk}/update/', {'lines': [
            {'id': line['id'], 'item': str(w.cement.pk), 'quantity': '150'}]}, format='json')
        self.assertEqual((response.json()['data']['amendment_no'], response.json()['data']['status']), (1, 'APPROVED'))
        self.assertEqual(self.client.post(f'{self.S}{pk}/close/', {'reason': 'Done'}, format='json')
                         .json()['data']['status'], 'CLOSED')

        listing = self.client.get(f'{self.S}fetch/', {'status': 'CLOSED,APPROVED', 'order_type': 'STANDARD'}).json()
        self.assertEqual(listing['results'][0]['id'], pk)
        lookups = self.client.get(f'{self.S}lookups/', {'company': str(w.company.pk)}).json()['data']
        self.assertEqual(lookups['warehouses'][0]['id'], str(w.warehouse.pk))
        self.assertEqual([t['code'] for t in lookups['tax_codes']], ['VAT15'])
        self.assertEqual(lookups['price_lists'][0]['id'], str(self.price_list.pk))

        blanket = self.client.post(f'{self.S}create/', {**payload, 'order_type': 'BLANKET',
                                                        'valid_until': str(TODAY + timedelta(days=30)),
                                                        'lines': [{'item': str(w.cement.pk), 'quantity': '10'}]},
                                   format='json').json()['data']['id']
        self.approve(SalesOrder.objects.get(pk=blanket))
        response = self.client.post(f'{self.S}{blanket}/call-off/', {'warehouse': str(w.warehouse.pk)}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        call_off = response.json()['data']['id']
        self.assertEqual(self.client.get(f'{self.S}{blanket}/detail/').json()['data']['lines'][0]['call_off_remaining'],
                         '0.000')
        self.assertEqual(self.client.post(f'{self.S}{call_off}/cancel/', {'reason': 'x'}, format='json')
                         .json()['data']['status'], 'CANCELLED')
        self.assertContains(self.client.post(f'{self.S}{call_off}/call-off/'), 'blanket orders only', status_code=400)

        draft = self.client.post(f'{self.S}create/', payload, format='json').json()['data']['id']
        self.assertEqual(self.client.delete(f'{self.S}{draft}/delete/').status_code, 200)
        self.assertContains(self.client.delete(f'{self.S}{pk}/delete/'), 'Only a draft', status_code=400)
        self.assertEqual(self.client.get(f'{self.S}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.S}get-model-history/').status_code, 200)

    def test_sales_order_api_errors(self):
        bad = '00000000-0000-0000-0000-000000000000'
        for method, path in (('get', f'{bad}/detail/'),):
            self.assertEqual(getattr(self.client, method)(f'{self.S}{path}').status_code, 404)
        for path in ('availability', 'credit', 'proforma', 'advance-receipts', 'get-history'):
            self.assertEqual(self.client.get(f'{self.S}{bad}/{path}/').status_code, 400, path)
        for path in ('from-quotation', f'{bad}/call-off', f'{bad}/delete'):
            method = self.client.delete if path.endswith('delete') else self.client.post
            self.assertEqual(method(f'{self.S}{path}/').status_code, 400, path)
        self.assertEqual(self.client.get(f'{self.S}lookups/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.S}fetch/', {'date_to': 'x'}).status_code, 400)

    def test_quotation_delete_refreshes_and_from_quotation_with_quote(self):
        w = self.w
        quotation = self.approved_quotation()
        response = self.client.post(f'{self.S}from-quotation/', {'quotation': str(quotation.pk),
                                                                 'order_type': 'STANDARD'}, format='json')
        order = response.json()['data']['id']
        self.assertEqual(Quotation.objects.get(pk=quotation.pk).status, QuotationStatus.CONVERTED)
        self.assertEqual(self.client.delete(f'{self.S}{order}/delete/').status_code, 200)
        self.assertEqual(Quotation.objects.get(pk=quotation.pk).status, QuotationStatus.APPROVED)

    def test_permission_gates(self):
        self.check_permission.return_value = False
        for url in (f'{self.Q}fetch/', f'{self.S}fetch/'):
            self.assertEqual(self.client.get(url).status_code, 403)
