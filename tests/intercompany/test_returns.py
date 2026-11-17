"""
Phase 8a: a buyer's purchase return / price claim on inter-company goods is mirrored into the seller.

    buyer QC rejects → debit note POSTED → seller DRAFT sales return → received → DRAFT credit note → posted
"""
from decimal import Decimal
from unittest.mock import patch

from accounting.intercompany.models import IntercompanyReturnLink, LinkStatus
from tests.intercompany.base import D, IntercompanyTestBase

CN_SUBMIT = 'sales.sales_return.utils.note_service.submit_for_signatory'
CN_APPROVER = 'sales.sales_return.utils.note_service.final_approver'
ZERO = Decimal('0')


def voucher_lines(entry):
    lines = {}
    for line in entry.lines.select_related('account'):
        debit, credit = lines.get(line.account.code, (ZERO, ZERO))
        lines[line.account.code] = (debit + line.debit, credit + line.credit)
    return lines


class ReturnTestBase(IntercompanyTestBase):

    def flow(self, quantity='10', bill=True):
        """Order, deliver and (optionally) invoice + bill; the buyer's GRN approved."""
        order = self.approve(self.order(lines=[
            {'item': self.s.cement, 'quantity': D(quantity), 'unit_price': D('500')}]))
        delivery = self.deliver(order, [quantity])
        grn = self.approve_grn(delivery.intercompany_link.grn)
        invoice = billed = None
        if bill:
            invoice = self.invoice([delivery])
            billed = self.post_bill(invoice.intercompany_link.vendor_bill)
        return order, delivery, grn, invoice, billed

    def debit_note(self, grn, quantity, reason='RETURN', adjustment=None):
        """Buyer QC rejects ``quantity`` of the GRN's line and the resulting debit note posts."""
        from inventory_management.quality_control.models import QCInspection, QCInspectionLine, QCLineDisposition
        from procurement.purchase_debit_note.models import ProcurementDebitNote
        from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
        b = self.b
        grn_line = grn.line_items.get()
        disposition = {'RETURN': QCLineDisposition.REJECT_RETURN, 'SCRAP': QCLineDisposition.REJECT_SCRAP,
                       'PRICE_ADJUSTMENT': QCLineDisposition.CONDITIONAL}[reason]
        if reason == 'SCRAP':
            from tests.intercompany.base import _account
            b.procurement_config.rejected_goods_loss_account = _account(b, '5600', 'Rejected goods', 'EXPENSE', 'DEBIT')
            b.procurement_config.save()
        qc = QCInspection.objects.create(company=b.company, grn=grn, created_by=b.employee)
        accepted = grn_line.received_quantity - D(quantity) if reason == 'PRICE_ADJUSTMENT' else D('0')
        qc_line = QCInspectionLine.objects.create(
            qc=qc, grn_line=grn_line, item=grn_line.po_line_item.item, received_quantity=grn_line.received_quantity,
            accepted_quantity=accepted, rejected_quantity=D(quantity), disposition=disposition,
            defect_reason='Damaged', price_adjustment=D(adjustment or '0'), created_by=b.employee)
        if accepted:
            # A conditional accept releases the goods first; the price claim then lowers their value.
            from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
            QCInspectionService()._stock_service.release_to_available(qc_line, accepted, b.approver)
        service = DebitNoteService()
        note = service.create_for_qc_lines(qc, [qc_line], reason, b.employee)
        service._execute_posting_cascade(ProcurementDebitNote.objects.get(pk=note.pk), b.approver)
        return ProcurementDebitNote.objects.get(pk=note.pk)

    def receive(self, sales_return):
        from sales.sales_return.utils import return_service
        return return_service.receive(sales_return, self.s.employee)

    def post_credit_note(self, note):
        from sales.sales_return.models import CreditNote
        from sales.sales_return.utils import note_service
        with patch(CN_SUBMIT):
            note_service.submit_credit_note(note, self.s.employee)
        with patch(CN_APPROVER, return_value=self.s.approver):
            note_service.CreditNoteApprovalHandler.post_approval_logic(note.pk)
        return CreditNote.objects.get(pk=note.pk)

    def open_on(self, invoice):
        from sales.receivables.utils.ar_open_items import ar_open_items
        return next((i.open_base for i in ar_open_items(self.s.company, self.customer, None)
                     if i.kind == 'invoice' and i.obj.pk == invoice.pk), ZERO)


class BilledReturnTests(ReturnTestBase):

    def test_a_billed_return_becomes_a_seller_return_then_a_credit_note_at_due_from(self):
        from sales.sales_return.models import ReturnCondition, ReturnStatus
        _, delivery, grn, invoice, bill = self.flow()
        dn = self.debit_note(grn, '2')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertEqual((link.status, link.message), (LinkStatus.MIRRORED, ''))

        sales_return = link.sales_return
        self.assertEqual(sales_return.status, ReturnStatus.DRAFT)
        self.assertEqual((sales_return.company, sales_return.delivery, sales_return.invoice),
                         (self.s.company, delivery, invoice))
        line = sales_return.lines.get()
        self.assertEqual((line.quantity, line.condition), (D('2'), ReturnCondition.DAMAGED))
        self.assertIn(dn.debit_note_no, sales_return.reason)

        sales_return = self.receive(sales_return)
        link.refresh_from_db()
        note = sales_return.credit_note
        self.assertEqual((link.credit_note, link.note_no, link.status), (note, note.note_no, LinkStatus.MIRRORED))
        self.assertEqual(note.grand_total, D('1150.00'))

        note = self.post_credit_note(note)
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.CREDITED)
        lines = voucher_lines(note.journal_entry)
        self.assertEqual(lines[self.due_from.code], (ZERO, D('1150.00')))
        self.assertNotIn(self.s.ar.code, lines)

        # Both sides now owe / are owed the same: 5,750 − 1,150.
        bill.refresh_from_db()
        buyer_credit = sum((Decimal(c['amount_base']) for c in dn.line_items.get().bill_credits), ZERO)
        self.assertEqual(buyer_credit, D('1150.000'))
        self.assertEqual(self.open_on(invoice), D('4600.00'))
        self.assertEqual(bill.open_amount, D('4600.000'))

    def test_two_returns_on_one_delivery_each_get_their_own_seller_return(self):
        _, _, grn, _, _ = self.flow()
        first = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        self.receive(first.sales_return)
        second = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '3'))
        self.assertEqual(second.status, LinkStatus.MIRRORED)
        self.assertEqual(second.sales_return.lines.get().quantity, D('3'))
        self.assertNotEqual(first.sales_return_id, second.sales_return_id)

    def test_summaries_point_each_side_at_the_other(self):
        from accounting.intercompany.utils.intercompany_service import summary_for
        _, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '1')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertEqual(summary_for(dn)['kind'], 'sales_return')
        self.assertEqual(summary_for(dn)['number'], link.return_no)
        self.assertEqual(summary_for(link.sales_return)['kind'], 'debit_note')
        self.assertEqual(summary_for(link.sales_return)['number'], dn.debit_note_no)
        note = self.receive(link.sales_return).credit_note
        self.assertEqual(summary_for(dn)['kind'], 'credit_note')
        self.assertEqual(summary_for(note)['id'], str(dn.pk))


class UnbilledAndOtherReasonTests(ReturnTestBase):

    def test_a_return_before_invoicing_needs_no_credit_note_and_trims_what_can_be_billed(self):
        from sales.delivery.models import DeliveryLine
        _, delivery, grn, _, _ = self.flow(bill=False)
        dn = self.debit_note(grn, '4')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertIsNone(link.sales_return.invoice)
        self.receive(link.sales_return)
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.CREDITED)
        self.assertIsNone(link.credit_note)
        self.assertEqual(DeliveryLine.objects.get(delivery=delivery).returned_quantity, D('4'))

    def test_a_price_adjustment_becomes_a_draft_credit_note_on_the_billed_line(self):
        from sales.sales_return.models import CreditNoteReason, NoteStatus
        _, _, grn, invoice, _ = self.flow()
        dn = self.debit_note(grn, '0', reason='PRICE_ADJUSTMENT', adjustment='300')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertEqual((link.status, link.sales_return), (LinkStatus.MIRRORED, None))
        note = link.credit_note
        self.assertEqual((note.status, note.reason, note.invoice), (NoteStatus.DRAFT, CreditNoteReason.PRICE_ADJUSTMENT,
                                                                    invoice))
        self.assertEqual((note.net_amount, note.grand_total), (D('300.00'), D('345.00')))
        buyer = dn.line_items.get().bill_credits[0]
        self.assertEqual(Decimal(buyer['goods_base']) + Decimal(buyer['vat_base']), D('345.000'))
        self.post_credit_note(note)
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.CREDITED)

    def test_a_price_adjustment_before_invoicing_is_flagged_for_the_seller(self):
        _, _, grn, _, _ = self.flow(bill=False)
        dn = self.debit_note(grn, '0', reason='PRICE_ADJUSTMENT', adjustment='300')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertEqual(link.status, LinkStatus.EXCEPTION)
        self.assertIn('not invoiced yet', link.message)

    def test_scrap_is_the_buyer_own_loss(self):
        _, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '1', reason='SCRAP')
        self.assertFalse(IntercompanyReturnLink.objects.filter(debit_note=dn).exists())

    def test_an_ordinary_supplier_debit_note_is_untouched(self):
        from accounting.intercompany.utils.intercompany_service import on_debit_note_posted
        from procurement.purchase_debit_note.models import ProcurementDebitNote
        from supplier_management.models import Supplier
        _, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '1')
        IntercompanyReturnLink.objects.all().delete()
        other = Supplier.objects.create(
            company=self.b.company, supplier_name='Other', office_address='Dhaka', bank_name='Bank',
            branch_name='Main', account_name='Other', account_no='2', bank_routing_no='2')
        ProcurementDebitNote.objects.filter(pk=dn.pk).update(supplier=other)
        self.assertIsNone(on_debit_note_posted(ProcurementDebitNote.objects.get(pk=dn.pk)))
        self.assertFalse(IntercompanyReturnLink.objects.exists())
        # And mirroring is idempotent for the real one.
        ProcurementDebitNote.objects.filter(pk=dn.pk).update(supplier=self.vendor)
        first = on_debit_note_posted(ProcurementDebitNote.objects.get(pk=dn.pk))
        self.assertIsNone(on_debit_note_posted(ProcurementDebitNote.objects.get(pk=dn.pk)))
        self.assertEqual(IntercompanyReturnLink.objects.get().pk, first.pk)


class SellerSideProblemTests(ReturnTestBase):

    def test_a_seller_that_cannot_take_it_back_does_not_block_the_buyer(self):
        from procurement.purchase_debit_note.models import DebitNoteStatus
        from sales.sales_return.models import SalesReturn
        from sales.sales_return.utils import return_service
        _, delivery, grn, invoice, _ = self.flow()
        # The seller already took 9 back by hand.
        return_service.create_return(delivery, self.s.employee, [
            {'delivery_line': delivery.lines.get().pk, 'quantity': D('9')}], {'invoice': invoice})
        dn = self.debit_note(grn, '2')
        self.assertEqual(dn.status, DebitNoteStatus.POSTED)
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        self.assertEqual((link.status, link.sales_return), (LinkStatus.EXCEPTION, None))
        self.assertIn('can still be taken back', link.message)
        self.assertEqual(SalesReturn.objects.filter(company=self.s.company).count(), 1)

    def test_cancelling_the_mirrored_return_flags_the_link(self):
        from sales.sales_return.utils import return_service
        _, _, grn, _, _ = self.flow()
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        return_service.cancel(link.sales_return, self.s.employee, 'wrong goods')
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.EXCEPTION)
        self.assertIn('cancelled', link.message)

    def test_reversing_the_credit_note_flags_the_link(self):
        from sales.sales_return.utils import note_service
        _, _, grn, _, _ = self.flow()
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        note = self.post_credit_note(self.receive(link.sales_return).credit_note)
        note_service.reverse_credit_note(note, self.s.employee, 'posted twice')
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.EXCEPTION)
        self.assertIn('reversed', link.message)

    def test_cancelling_a_draft_credit_note_flags_the_link(self):
        from sales.sales_return.utils import note_service
        _, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '0', reason='PRICE_ADJUSTMENT', adjustment='100')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        note_service.cancel_credit_note(link.credit_note, self.s.employee, 'disputed')
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.EXCEPTION)


class DebitNoteChainCompanyTests(ReturnTestBase):
    """Like the GRN and bill: the debit note and QC chains come from the document's company."""

    def _engine_filter(self, submit):
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        with patch.object(ERPSignatoryEngine.objects, 'get', side_effect=ERPSignatoryEngine.DoesNotExist) as get, \
                patch('system_manager.signatory_layer.models.ERPSignatoryApproval.create_approvals_for_task'):
            try:
                submit()
            except Exception:
                pass
        return get.call_args.kwargs

    def test_debit_note_submit_uses_the_note_company(self):
        from inventory_management.quality_control.models import QCInspection, QCInspectionLine, QCLineDisposition
        from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
        _, _, grn, _, _ = self.flow()
        grn_line = grn.line_items.get()
        qc = QCInspection.objects.create(company=self.b.company, grn=grn, created_by=self.b.employee)
        qc_line = QCInspectionLine.objects.create(
            qc=qc, grn_line=grn_line, item=grn_line.po_line_item.item, received_quantity=D('10'),
            rejected_quantity=D('1'), disposition=QCLineDisposition.REJECT_RETURN, defect_reason='Damaged',
            created_by=self.b.employee)
        note = DebitNoteService().create_for_qc_lines(qc, [qc_line], 'RETURN', self.b.employee)
        kwargs = self._engine_filter(lambda: DebitNoteService().submit_for_approval(note, self.s.employee))
        self.assertEqual(kwargs['company'], self.b.company)

    def test_qc_submit_uses_the_inspection_company(self):
        from inventory_management.quality_control.models import QCInspection, QCInspectionLine
        from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
        _, _, grn, _, _ = self.flow()
        grn_line = grn.line_items.get()
        qc = QCInspection.objects.create(company=self.b.company, grn=grn, created_by=self.b.employee)
        QCInspectionLine.objects.create(qc=qc, grn_line=grn_line, item=grn_line.po_line_item.item,
                                        received_quantity=D('10'), accepted_quantity=D('10'),
                                        created_by=self.b.employee)
        kwargs = self._engine_filter(lambda: QCInspectionService().submit_for_approval(qc, self.s.employee))
        self.assertEqual(kwargs.get('company'), self.b.company)


class ReturnReportTests(ReturnTestBase):
    """Reconciliation and elimination see the return leg; the reasons always add up to the difference."""

    def explained(self, result):
        self.assertEqual(sum((r['amount'] for r in result.reasons), ZERO), result.totals['difference'])
        return {r['reason']: r['amount'] for r in result.reasons}

    def test_a_return_is_credit_in_transit_until_the_seller_credit_note_posts(self):
        from accounting.intercompany.utils import reports as icr
        _, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '2')
        result = icr.reconcile(self.relation)
        self.assertEqual(result.totals['difference'], D('1150.00'))
        self.assertEqual(self.explained(result), {'Credit in transit': D('1150.00')})
        row = result.returns[0]
        self.assertEqual((row['debit_note_no'], row['buyer_credit'], row['seller_credit']),
                         (dn.debit_note_no, D('1150.00'), ZERO))
        self.assertIn('has not received return', row['reason'])
        self.assertTrue(result.rows[0]['reason'].startswith('Credit in transit'))

        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        note = self.receive(link.sales_return).credit_note
        self.assertIn(f'credit note {note.note_no} is draft', icr.reconcile(self.relation).returns[0]['reason'])
        self.post_credit_note(note)
        result = icr.reconcile(self.relation)
        self.assertEqual((result.totals['difference'], result.reasons), (D('0'), []))
        self.assertEqual((result.totals['seller_due_from'], result.totals['buyer_due_to']), (D('4600'), D('4600')))
        self.assertEqual(result.returns[0]['difference'], ZERO)
        self.assertEqual(result.totals['ledger_difference'], ZERO)

    def test_a_return_after_the_bill_was_settled_still_reconciles(self):
        from accounting.intercompany.utils import reports as icr
        from sales.receivables.utils import settlement_service as ss
        from tests.intercompany.test_reports import ICReportBase
        _, _, grn, invoice, bill = self.flow()
        self.pay_bill(bill, '5750')
        receipt = ICReportBase.seller_receipt(self, '5750')
        ss.allocate(self.customer, ss.find_item(self.customer, 'invoice', invoice.pk), receipt, '5750',
                    self.s.employee)

        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        result = icr.reconcile(self.relation)                       # buyer holds a 1,150 supplier credit
        self.assertEqual(result.totals['difference'], D('1150.00'))
        self.assertEqual(self.explained(result), {'Credit in transit': D('1150.00')})
        self.assertEqual([c['side'] for c in result.credits], ['buyer'])

        self.post_credit_note(self.receive(link.sales_return).credit_note)
        result = icr.reconcile(self.relation)                       # ... and the seller an unused credit note
        self.assertEqual(sorted(c['side'] for c in result.credits), ['buyer', 'seller'])
        self.assertEqual((result.totals['seller_due_from'], result.totals['buyer_due_to']),
                         (D('-1150.00'), D('-1150.00')))
        self.assertEqual((result.totals['difference'], result.reasons), (D('0'), []))

    def test_a_return_on_an_unsettled_bill_paid_short_explains_both_parts(self):
        from accounting.intercompany.utils import reports as icr
        _, _, grn, _, bill = self.flow()
        self.pay_bill(bill, '5000')                                 # 750 still owed
        self.debit_note(grn, '2')                                   # credit 1,150 → 400 supplier credit
        result = icr.reconcile(self.relation)
        # Seller still open 5,750; buyer holds a 400 supplier credit: 6,150 = 1,150 credit + 5,000 paid.
        self.assertEqual(result.totals['difference'], D('6150.00'))
        self.assertEqual(self.explained(result), {'Credit in transit': D('1150.00'), 'Cash in transit': D('5000.00')})

    def test_an_exception_shows_as_needs_attention(self):
        from accounting.intercompany.utils import reports as icr
        from sales.sales_return.utils import return_service
        _, _, grn, _, _ = self.flow()
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        return_service.cancel(link.sales_return, self.s.employee, 'no')
        result = icr.reconcile(self.relation)
        self.assertTrue(result.returns[0]['reason'].startswith('Needs attention'))
        self.assertEqual(self.explained(result), {'Needs attention': D('1150.00')})

    def test_elimination_nets_returns_out_of_revenue_cost_and_purchases(self):
        from accounting.intercompany.utils import reports as icr
        from datetime import timedelta
        from tests.intercompany.base import TODAY
        _, delivery, grn, _, _ = self.flow()
        before = icr.eliminate(self.relation, TODAY - timedelta(days=1), TODAY + timedelta(days=1)).totals
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        sales_return = self.receive(link.sales_return)
        self.post_credit_note(sales_return.credit_note)
        result = icr.eliminate(self.relation, TODAY - timedelta(days=1), TODAY + timedelta(days=1))
        t = result.totals
        self.assertEqual(t['revenue'], before['revenue'] - D('1000.00'))
        self.assertEqual(t['cost'], before['cost'] - sales_return.total_cost)
        self.assertEqual(t['purchases'], before['purchases'] - D('1000.00'))
        self.assertEqual(t['timing'], before['timing'])
        self.assertEqual(len(result.returns), 1)
        self.assertEqual(result.returns[0]['revenue'], D('-1000.00'))


class ReturnAPITests(ReturnTestBase):

    def test_relation_links_list_returns_and_details_carry_the_other_side(self):
        from rest_framework.test import APIRequestFactory
        from accounting.intercompany.serializers import OrderLinkSerializer
        from procurement.purchase_debit_note.serializers.debit_note_serializers import DebitNoteDetailSerializer
        from sales.sales_return.serializers import CreditNoteDetailSerializer, SalesReturnDetailSerializer
        order, _, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '2')
        link = IntercompanyReturnLink.objects.get(debit_note=dn)
        data = OrderLinkSerializer(order.intercompany_link).data
        self.assertEqual(len(data['returns']), 1)
        row = data['returns'][0]
        self.assertEqual((row['debit_note_no'], row['return_no'], row['status'], row['reason_type']),
                         (dn.debit_note_no, link.return_no, 'MIRRORED', 'RETURN'))
        self.assertEqual(SalesReturnDetailSerializer(link.sales_return).data['intercompany']['kind'], 'debit_note')
        note = self.receive(link.sales_return).credit_note
        self.assertEqual(CreditNoteDetailSerializer(note).data['intercompany']['number'], dn.debit_note_no)
        request = APIRequestFactory().get('/')
        request.user = None
        with patch('procurement.purchase_debit_note.serializers.debit_note_serializers.ERPSignatoryApprovalUtils'):
            summary = DebitNoteDetailSerializer(dn, context={'request': request}).data['intercompany']
        self.assertEqual((summary['kind'], summary['number']), ('credit_note', note.note_no))


from tests.intercompany.test_reports import ReportAPITests as _ReportAPI, authenticate  # noqa: E402


class ReturnHubReportTests(ReturnTestBase):
    get = _ReportAPI.get

    def setUp(self):
        super().setUp()
        authenticate(self)

    def test_hub_reports_show_returns_and_credits(self):
        from tests.intercompany.base import TODAY
        from sales.receivables.utils import settlement_service as ss
        from tests.intercompany.test_reports import ICReportBase
        _, _, grn, invoice, bill = self.flow()
        self.pay_bill(bill, '5750')
        receipt = ICReportBase.seller_receipt(self, '5750')
        ss.allocate(self.customer, ss.find_item(self.customer, 'invoice', invoice.pk), receipt, '5750',
                    self.s.employee)
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        self.post_credit_note(self.receive(link.sales_return).credit_note)
        data = self.get('intercompany-reconciliation').json()
        headers = [s.get('header') for s in data['sections']]
        self.assertIn('Buyer returns and price claims', headers)
        self.assertIn('Credits not used yet', headers)
        data = self.get('intercompany-elimination', date_from=TODAY.isoformat(), date_to=TODAY.isoformat()).json()
        self.assertIn('Returns and price claims in the period', [s.get('header') for s in data['sections']])
        self.assertEqual(self.get('intercompany-reconciliation', kind='pdf')['Content-Type'], 'application/pdf')
        self.assertIn('spreadsheet', self.get('intercompany-elimination', kind='excel',
                                              date_from=TODAY.isoformat(), date_to=TODAY.isoformat())['Content-Type'])


class BuyerCanInspectMirroredReceiptsTests(ReturnTestBase):
    """A mirrored PO has no requisition: its receipts must still be offered for QC and debit notes."""

    def test_company_po_grns_q_finds_a_receipt_on_a_po_without_requisition(self):
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService
        _, _, grn, _, _ = self.flow(bill=False)
        q = GRNCreationService.company_po_grns_q
        self.assertTrue(GoodsReceiptNote.objects.filter(q(self.b.company.pk), pk=grn.pk).exists())
        self.assertTrue(GoodsReceiptNote.objects.filter(q(self.b.company.pk, user_locations=[]), pk=grn.pk).exists())
        self.assertFalse(GoodsReceiptNote.objects.filter(q(self.s.company.pk), pk=grn.pk).exists())
        from inventory_management.quality_control.models import QCInspection
        qc = QCInspection.objects.create(company=self.b.company, grn=grn, created_by=self.b.employee)
        self.assertTrue(QCInspection.objects.filter(q(self.b.company.pk, prefix='grn__'), pk=qc.pk).exists())


class MirroredSellerDocumentDeleteTests(ReturnTestBase):

    def test_a_mirrored_draft_return_cannot_be_deleted_only_cancelled(self):
        from tests.intercompany.test_reports import authenticate
        authenticate(self)
        _, _, grn, _, _ = self.flow()
        link = IntercompanyReturnLink.objects.get(debit_note=self.debit_note(grn, '2'))
        response = self.client.delete(f'/api/sales/returns/{link.sales_return_id}/delete/',
                                      QUERY_STRING=f'company_id={self.s.company.pk}')
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('Cancel it instead', response.content.decode())
        link.refresh_from_db()
        self.assertIsNotNone(link.sales_return_id)


class DebitNoteNumberTests(ReturnTestBase):

    def test_purchase_debit_notes_do_not_share_the_delivery_note_code(self):
        _, delivery, grn, _, _ = self.flow()
        dn = self.debit_note(grn, '1')
        self.assertIn('-PDN-', dn.debit_note_no)
        self.assertIn('-DN-', delivery.delivery_no)
        self.assertEqual(self.debit_note(grn, '1').debit_note_no.rsplit('-', 1)[1],
                         str(int(dn.debit_note_no.rsplit('-', 1)[1]) + 1))
