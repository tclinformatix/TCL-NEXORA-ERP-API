"""Phase 7a (I-02): seller order → buyer PO, delivery → draft GRN, invoice + approved GRN → vendor bill."""
from django.core.exceptions import ValidationError

from accounting.intercompany.models import (
    IntercompanyDeliveryLink, IntercompanyInvoiceLink, IntercompanyItemMap, IntercompanyOrderLink, LinkStatus,
)
from accounting.intercompany.utils.intercompany_service import on_grn_approved, summary_for, try_mirror_bill
from inventory_management.manage_material_recieve.models import GoodsReceiptNote, GoodsReceiptNoteStatus
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderStatusChoices
from procurement.vendor_bill.models import BillStatus, VendorBill
from sales.sales_order.models import SalesOrder, SalesOrderStatus

from tests.intercompany.base import D, IntercompanyTestBase
from tests.sales_management.base import voucher_lines


class OrderMirrorTests(IntercompanyTestBase):

    def test_approval_creates_an_approved_buyer_po_with_mapped_items_and_prices(self):
        s, b = self.s, self.b
        order = self.approve(self.order(lines=[
            {'item': s.cement, 'quantity': D('10'), 'unit_price': D('500')},
            {'item': s.sand, 'quantity': D('4'), 'unit_price': D('1000'), 'discount_percent': D('10')},
        ]))
        self.assertEqual(order.status, SalesOrderStatus.APPROVED)
        po = order.intercompany_link.purchase_order
        self.assertEqual(po.company, b.company)
        self.assertEqual(po.status, PurchaseOrderStatusChoices.APPROVED)
        self.assertEqual((po.supplier, po.purchaser, po.approved_by), (self.vendor, b.employee, b.employee))
        self.assertTrue(po.po_no.startswith('BUY-PO-'))
        lines = {l.item_id: l for l in po.line_items.all()}
        self.assertEqual(set(lines), {b.cement.pk, self.buyer_sand.pk})
        cement, sand = lines[b.cement.pk], lines[self.buyer_sand.pk]
        self.assertEqual((cement.ordered_quantity, cement.unit_price, cement.order_unit), (D('10'), D('500'), b.uom))
        self.assertEqual(sand.discount_amount, D('400'))
        self.assertEqual(cement.vat_tax_code, self.buyer_vat)
        # The buyer PO carries exactly the seller's taxable value and VAT.
        self.assertEqual(po.grand_total, order.grand_total)
        self.assertEqual(summary_for(order)['number'], po.po_no)
        self.assertEqual(summary_for(po)['number'], order.order_no)

    def test_submit_refuses_unmapped_lines_and_missing_relation(self):
        s = self.s
        IntercompanyItemMap.objects.filter(relation=self.relation).delete()
        with self.assertRaisesMessage(ValidationError, 'no Buyer Co item with SKU IC01-CEM'):
            self.submit(self.order())
        self.relation.is_active = False
        self.relation.save()
        with self.assertRaisesMessage(ValidationError, 'has no active inter-company relation'):
            self.submit(self.order(lines=[{'item': s.sand, 'quantity': D('1'), 'unit_price': D('900')}]))

    def test_sku_match_needs_the_same_unit(self):
        from inventory_management.models import Item
        Item.objects.filter(pk=self.buyer_sand.pk).update(purchase_uom=self.b.uom)
        with self.assertRaisesMessage(ValidationError, 'add an item map with the buyer unit'):
            self.submit(self.order(lines=[{'item': self.s.sand, 'quantity': D('1'), 'unit_price': D('900')}]))

    def test_broken_relation_is_caught_before_mirroring(self):
        from accounting.intercompany.models import IntercompanyRelation
        IntercompanyRelation.objects.filter(pk=self.relation.pk).update(due_to_account=self.b.revenue)
        with self.assertRaisesMessage(ValidationError, 'needs fixing first'):
            self.submit(self.order())

    def test_a_mirror_failure_rolls_the_approval_back(self):
        from unittest.mock import patch
        order = self.submit(self.order())
        with patch('accounting.intercompany.utils.intercompany_service._create_po', side_effect=ValidationError('boom')):
            with self.assertRaises(ValidationError):
                self.approve_pending(order)
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrderStatus.PENDING_APPROVAL)
        self.assertFalse(PurchaseOrder.objects.filter(company=self.b.company).exists())

    def approve_pending(self, order):
        from unittest.mock import patch
        from sales.sales_order.utils import sales_order_service as so
        from tests.intercompany.base import SO_APPROVER
        with patch(SO_APPROVER, return_value=self.s.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(order.pk)

    def test_amendment_keeps_the_po_in_step(self):
        from sales.sales_order.utils import sales_order_service as so
        s = self.s
        order = self.approve(self.order())
        line = order.lines.get()
        from unittest.mock import patch
        from tests.intercompany.base import SO_SUBMIT
        with patch(SO_SUBMIT):   # 6 cement + 2 sand is worth more than 10 cement: back to approval
            so.save_sales_order(order, {'lines': [
                {'id': line.pk, 'item': s.cement, 'quantity': D('6'), 'unit_price': D('500')},
                {'item': s.sand, 'quantity': D('2'), 'unit_price': D('1500')},
            ]}, s.employee)
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).status, SalesOrderStatus.PENDING_APPROVAL)
        self.approve_pending(order)
        # A cut that does not need re-approval is applied to the PO at once.
        line = SalesOrder.objects.get(pk=order.pk).lines.get(item=s.sand)
        so.save_sales_order(SalesOrder.objects.get(pk=order.pk), {'lines': [
            {'id': SalesOrder.objects.get(pk=order.pk).lines.get(item=s.cement).pk, 'item': s.cement,
             'quantity': D('6'), 'unit_price': D('500')},
            {'id': line.pk, 'item': s.sand, 'quantity': D('2'), 'unit_price': D('900')},
        ]}, s.employee)
        po = PurchaseOrder.objects.get(pk=order.intercompany_link.purchase_order_id)
        quantities = sorted((l.item.name, l.ordered_quantity) for l in po.line_items.select_related('item'))
        self.assertEqual(quantities, [('Cement', D('6')), ('Sand (bought)', D('2'))])
        self.assertEqual(po.grand_total, SalesOrder.objects.get(pk=order.pk).grand_total)

    def test_cancel_cancels_the_po_and_close_trims_it_to_what_was_delivered(self):
        from sales.sales_order.utils import sales_order_service as so
        first = self.approve(self.order())
        so.cancel_order(first, self.s.employee, 'Not needed')
        self.assertEqual(first.intercompany_link.purchase_order.__class__.objects.get(
            pk=first.intercompany_link.purchase_order_id).status, PurchaseOrderStatusChoices.CANCELLED)

        second = self.approve(self.order())
        self.deliver(second, ['4'])
        so.close_order(SalesOrder.objects.get(pk=second.pk), self.s.employee, 'Short close')
        po_line = second.intercompany_link.purchase_order.line_items.get()
        self.assertEqual(po_line.ordered_quantity, D('4'))

    def test_standard_orders_are_untouched(self):
        from customer_management.models import Customer
        from sales.sales_order.utils import sales_order_service as so
        from tests.intercompany.base import SO_APPROVER, SO_SUBMIT
        from unittest.mock import patch
        s = self.s
        walk_in = Customer.objects.create(company=s.company, customer_name='Walk-in', credit_limit=D('100000'))
        order = so.save_sales_order(SalesOrder(company=s.company), {
            'customer': walk_in, 'warehouse': s.warehouse,
            'lines': [{'item': s.cement, 'quantity': D('1'), 'unit_price': D('500')}]}, s.employee)
        with patch(SO_SUBMIT):
            so.submit_sales_order(order, s.employee)
        with patch(SO_APPROVER, return_value=s.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        self.assertFalse(IntercompanyOrderLink.objects.exists())
        self.assertIsNone(summary_for(SalesOrder.objects.get(pk=order.pk)))


class DeliveryAndBillTests(IntercompanyTestBase):

    def test_full_flow_invoice_waits_for_the_grn_then_bills_at_due_to(self):
        s, b = self.s, self.b
        order = self.approve(self.order())
        delivery = self.deliver(order, ['10'])
        d_link = delivery.intercompany_link
        grn = d_link.grn
        self.assertEqual((grn.status, grn.challan_no, grn.warehouse), (GoodsReceiptNoteStatus.DRAFT,
                                                                       delivery.delivery_no, b.warehouse))
        self.assertEqual(grn.line_items.get().received_quantity, D('10'))
        self.assertEqual(summary_for(delivery)['number'], grn.grn_no)

        invoice = self.invoice([delivery])
        # Seller: due-from instead of trade receivable.
        lines = voucher_lines(invoice.journal_entry)
        self.assertEqual(lines[self.due_from.code], (D('5750.00'), D('0')))
        self.assertNotIn(s.ar.code, lines)
        self.assertEqual(lines[s.revenue.code], (D('0'), D('5000.00')))
        i_link = invoice.intercompany_link
        self.assertEqual(i_link.status, LinkStatus.AWAITING_GRN)
        self.assertIsNone(i_link.vendor_bill)

        self.approve_grn(grn)
        i_link.refresh_from_db()
        self.assertEqual(i_link.status, LinkStatus.BILLED)
        bill = i_link.vendor_bill
        self.assertEqual((bill.status, bill.supplier_invoice_no, bill.supplier), (BillStatus.DRAFT,
                                                                                  invoice.invoice_no, self.vendor))
        self.assertTrue(bill.is_system_created)
        self.assertEqual(bill.line_items.get().billed_quantity, D('10'))
        # Idempotent: neither hook makes a second bill.
        self.assertIsNone(try_mirror_bill(i_link))
        self.assertEqual(on_grn_approved(grn), [])
        self.assertEqual(VendorBill.objects.filter(company=b.company).count(), 1)

        bill = self.post_bill(bill)
        self.assertEqual(bill.status, BillStatus.POSTED)
        self.assertEqual(bill.ap_account, self.due_to)
        buyer_lines = voucher_lines(bill.journal_entry)
        self.assertEqual(buyer_lines[self.due_to.code], (D('0'), D('5750.00')))
        self.assertNotIn(b.ap.code, buyer_lines)
        self.assertEqual(buyer_lines[b.input_vat.code][0], D('750.00'))
        self.assertEqual(sum(l.debit for l in bill.journal_entry.lines.all()),
                         sum(l.credit for l in bill.journal_entry.lines.all()))

    def test_grn_approved_first_bills_at_invoice_time(self):
        order = self.approve(self.order())
        delivery = self.deliver(order, ['10'])
        self.approve_grn(delivery.intercompany_link.grn)
        invoice = self.invoice([delivery])
        self.assertEqual(invoice.intercompany_link.status, LinkStatus.BILLED)
        self.assertEqual(invoice.intercompany_link.vendor_bill.line_items.get().invoice_unit_price, D('500'))

    def test_ic_revenue_account_when_set(self):
        self.relation.ic_revenue_account = self.ic_revenue
        self.relation.save()
        order = self.approve(self.order())
        invoice = self.invoice([self.deliver(order, ['10'])])
        lines = voucher_lines(invoice.journal_entry)
        self.assertEqual(lines[self.ic_revenue.code], (D('0'), D('5000.00')))
        self.assertNotIn(self.s.revenue.code, lines)

    def test_partial_deliveries_and_two_invoices_make_two_bills(self):
        order = self.approve(self.order())
        first, second = self.deliver(order, ['4']), self.deliver(SalesOrder.objects.get(pk=order.pk), ['6'])
        for d in (first, second):
            self.approve_grn(d.intercompany_link.grn)
        bills = [self.invoice([d]).intercompany_link.vendor_bill for d in (first, second)]
        self.assertEqual(sorted(b.line_items.get().billed_quantity for b in bills), [D('4'), D('6')])
        po = PurchaseOrder.objects.get(pk=order.intercompany_link.purchase_order_id)
        self.assertEqual(po.line_items.get().received_quantity, D('10'))

    def test_invoice_must_come_from_ic_deliveries_of_one_order(self):
        from sales.sales_invoice.utils import invoice_service as inv
        from unittest.mock import patch
        from tests.intercompany.base import INV_SUBMIT
        first = self.deliver(self.approve(self.order()), ['2'])
        second = self.deliver(self.approve(self.order()), ['2'])
        invoice = inv.create_from_deliveries([first, second], self.s.employee)
        with patch(INV_SUBMIT), self.assertRaisesMessage(ValidationError, 'deliveries of one order only'):
            inv.submit_invoice(invoice, self.s.employee)
        from sales.sales_setup.models import InvoicePolicy, SalesAccountingConfig
        SalesAccountingConfig.objects.filter(company=self.s.company).update(invoice_policy=InvoicePolicy.ON_ORDER)
        order = self.approve(self.order())
        by_order = inv.create_from_order(order, self.s.employee, percent=D('50'))
        with patch(INV_SUBMIT), self.assertRaisesMessage(ValidationError, 'raised from deliveries'):
            inv.submit_invoice(by_order, self.s.employee)


class ReversalTests(IntercompanyTestBase):

    def test_reversing_a_delivery_deletes_the_draft_grn(self):
        from sales.delivery.utils import delivery_service as ds
        delivery = self.deliver(self.approve(self.order()), ['5'])
        grn_id = delivery.intercompany_link.grn_id
        ds.reverse(delivery, self.s.employee, 'Wrong truck')
        link = IntercompanyDeliveryLink.objects.get(delivery=delivery)
        self.assertEqual(link.status, LinkStatus.CANCELLED)
        self.assertFalse(GoodsReceiptNote.objects.filter(pk=grn_id).exists())
        self.assertTrue(link.grn_no)

    def test_reversing_after_the_buyer_approved_flags_an_exception(self):
        from sales.delivery.utils import delivery_service as ds
        delivery = self.deliver(self.approve(self.order()), ['5'])
        self.approve_grn(delivery.intercompany_link.grn)
        ds.reverse(delivery, self.s.employee, 'Wrong truck')
        link = IntercompanyDeliveryLink.objects.get(delivery=delivery)
        self.assertEqual(link.status, LinkStatus.EXCEPTION)
        self.assertIn('The buyer must reverse or reject it', link.message)

    def test_reversing_an_invoice_deletes_a_draft_bill_or_flags_a_posted_one(self):
        from sales.sales_invoice.utils import invoice_service as inv
        order = self.approve(self.order())
        first, second = self.deliver(order, ['4']), self.deliver(SalesOrder.objects.get(pk=order.pk), ['6'])
        for d in (first, second):
            self.approve_grn(d.intercompany_link.grn)
        draft_invoice, posted_invoice = self.invoice([first]), self.invoice([second])
        draft_bill_id = draft_invoice.intercompany_link.vendor_bill_id
        self.post_bill(posted_invoice.intercompany_link.vendor_bill)

        inv.reverse_invoice(draft_invoice, self.s.employee, 'Price error')
        inv.reverse_invoice(posted_invoice, self.s.employee, 'Price error')
        draft_link = IntercompanyInvoiceLink.objects.get(invoice=draft_invoice)
        posted_link = IntercompanyInvoiceLink.objects.get(invoice=posted_invoice)
        self.assertEqual(draft_link.status, LinkStatus.CANCELLED)
        self.assertFalse(VendorBill.objects.filter(pk=draft_bill_id).exists())
        self.assertEqual(posted_link.status, LinkStatus.EXCEPTION)
        self.assertIn('already posted', posted_link.message)

    def test_reversing_an_invoice_still_awaiting_the_grn_cancels_the_link(self):
        from sales.sales_invoice.utils import invoice_service as inv
        delivery = self.deliver(self.approve(self.order()), ['3'])
        invoice = self.invoice([delivery])
        inv.reverse_invoice(invoice, self.s.employee, 'Oops')
        link = IntercompanyInvoiceLink.objects.get(invoice=invoice)
        self.assertEqual(link.status, LinkStatus.CANCELLED)
        self.approve_grn(delivery.intercompany_link.grn)
        link.refresh_from_db()
        self.assertIsNone(link.vendor_bill)


class SignatoryChainByDocumentCompanyTests(IntercompanyTestBase):
    """A user who works across companies must not route one company's documents through their own chain."""

    def _engines_looked_up(self, submit):
        from unittest.mock import patch
        with patch('system_manager.signatory_layer.models.ERPSignatoryEngine.objects.get') as get, \
                patch('system_manager.signatory_layer.models.ERPSignatoryApproval.create_approvals_for_task'):
            submit()
        return [c.kwargs['company__reference_id'] for c in get.call_args_list]

    def test_grn_submit_uses_the_receipt_company_not_the_submitter(self):
        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        delivery = self.deliver(self.approve(self.order()), ['10'])
        grn = delivery.intercompany_link.grn
        # Submitted by the SELLER's employee; the receipt belongs to the buyer.
        refs = self._engines_looked_up(lambda: GRNApprovalService().submit_for_approval(grn, self.s.employee))
        self.assertEqual(refs, [self.b.company.reference_id])

    def test_vendor_bill_submit_uses_the_bill_company_not_the_submitter(self):
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        order = self.approve(self.order())
        delivery = self.deliver(order, ['10'])
        invoice = self.invoice([delivery])
        self.approve_grn(delivery.intercompany_link.grn)
        bill = invoice.intercompany_link.vendor_bill
        refs = self._engines_looked_up(lambda: VendorBillService().submit_for_approval(bill, self.s.employee))
        self.assertEqual(refs, [self.b.company.reference_id])


class SecondDeliveryAfterBillingTests(IntercompanyTestBase):

    def test_a_second_delivery_still_mirrors_once_the_first_bill_is_posted(self):
        """Posting bill 1 makes the PO Partially Billed; delivery 2 must still reach the buyer."""
        order = self.approve(self.order(lines=[{'item': self.s.sand, 'quantity': D('10'), 'unit_price': D('500')}]))
        d1 = self.deliver(order, ['6'])
        invoice = self.invoice([d1])
        self.approve_grn(d1.intercompany_link.grn)
        self.post_bill(invoice.intercompany_link.vendor_bill)
        po = PurchaseOrder.objects.get(pk=order.intercompany_link.purchase_order_id)
        self.assertEqual(po.status, PurchaseOrderStatusChoices.PARTIALLY_BILLED)

        d2 = self.deliver(order, ['4'])
        self.assertEqual(d2.intercompany_link.grn.status, GoodsReceiptNoteStatus.DRAFT)
        self.assertEqual(d2.intercompany_link.grn.line_items.get().received_quantity, D('4'))


class SettlementTests(IntercompanyTestBase):
    """I-03: the buyer pays its IC bill through an ordinary vendor payment; Due-to clears, trade AP is untouched."""

    def test_paying_an_ic_bill_debits_due_to_not_trade_ap(self):
        order = self.approve(self.order())
        delivery = self.deliver(order, ['10'])
        invoice = self.invoice([delivery])
        self.approve_grn(delivery.intercompany_link.grn)
        bill = self.post_bill(invoice.intercompany_link.vendor_bill)
        payment = self.pay_bill(bill, '5750')
        lines = voucher_lines(payment.journal_entry)
        self.assertEqual(lines[self.due_to.code], (D('5750.00'), D('0')))
        self.assertNotIn(self.b.ap.code, lines)
        # Due-to nets to zero across the bill and the payment.
        from accounting.models import JournalLine
        from django.db.models import Sum
        t = JournalLine.objects.filter(account=self.due_to).aggregate(d=Sum('debit'), c=Sum('credit'))
        self.assertEqual(t['d'], t['c'])
