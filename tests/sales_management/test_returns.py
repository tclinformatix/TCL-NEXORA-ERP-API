"""Phase 4a: sales returns (O-07), credit / debit notes (O-08), write-offs (O-09), receipt open amount (F-4)."""
from unittest.mock import patch

from django.core.exceptions import ValidationError

from accounting.models import JournalLine
from accounting.receipt_management.models import ReceiptAllocation
from accounting.receipt_management.utils.receipt_service import ReceiptService
from customer_management.utils.customer_ledger import customer_entity
from customer_management.utils.customer_overview import customer_overview
from django.contrib.contenttypes.models import ContentType
from inventory_management.stock_management.models import InventoryStockLedger, StockStatus, WarehouseStockBalance
from sales.receivables.models import ARSettlement, SettlementSource, WriteOffStatus
from sales.receivables.utils import settlement_service as ss
from sales.receivables.utils import write_off_service as wos
from sales.receivables.models import ARWriteOff
from sales.sales_invoice.utils import invoice_service as inv
from sales.sales_return.models import (
    CreditNote, CreditNoteReason, DebitNote, NoteStatus, ReturnStatus, SalesReturn,
)
from sales.sales_return.utils import note_service as ns
from sales.sales_return.utils import return_service as rs

from tests.sales_management.base import D, TODAY, APIMixin, voucher_lines
from tests.sales_management.test_collections import CollectionsTestBase

NOTE_SUBMIT = 'sales.sales_return.utils.note_service.submit_for_signatory'
NOTE_APPROVER = 'sales.sales_return.utils.note_service.final_approver'
NOTE_REJECTION = 'sales.sales_return.utils.note_service.rejection_of'


class ReturnsTestBase(CollectionsTestBase):

    def available(self, status=StockStatus.AVAILABLE):
        return sum((b.quantity for b in WarehouseStockBalance.objects.filter(
            item=self.w.cement, warehouse=self.w.warehouse, stock_status=status)), D('0'))

    def post_note(self, note):
        with patch(NOTE_SUBMIT):
            submit = ns.submit_credit_note if isinstance(note, CreditNote) else ns.submit_debit_note
            note = submit(note, self.w.employee)
        handler = ns.CreditNoteApprovalHandler if isinstance(note, CreditNote) else ns.DebitNoteApprovalHandler
        with patch(NOTE_APPROVER, return_value=self.w.approver):
            handler.post_approval_logic(note.pk)
        return type(note).objects.get(pk=note.pk)

    def invoiced(self, quantity='4'):
        order, delivery = self.delivered(deliver=quantity)
        invoice = self.post(inv.create_from_deliveries([delivery], self.w.employee))
        return delivery, invoice

    def ar_balance(self):
        lines = JournalLine.objects.filter(account=self.w.ar, subsidiary_entity=customer_entity(self.customer))
        return sum((l.debit - l.credit for l in lines), D('0'))


class SalesReturnTests(ReturnsTestBase):

    def test_invoiced_return_restocks_reverses_cogs_and_raises_credit_note(self):
        w = self.w
        delivery, invoice = self.invoiced()
        d_line = delivery.lines.get()
        stock_before = self.available()
        rows = rs.returnable_lines(delivery, invoice)
        self.assertEqual(rows[0]['returnable'], D('4'))
        sales_return = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '1'}],
                                        {'invoice': invoice, 'reason': 'Broken bags'})
        self.assertTrue(sales_return.return_no.startswith('SLS-SR-'))
        self.assertEqual(sales_return.lines.get().invoice_line, invoice.lines.get())
        sales_return = rs.receive(sales_return, w.employee)
        self.assertEqual(sales_return.status, ReturnStatus.RECEIVED)
        self.assertEqual(self.available(), stock_before + 1)
        cost = d_line.unit_cost
        self.assertEqual(sales_return.total_cost, cost)
        entry = sales_return.journal_entry
        self.assertEqual(entry.system_source, 'SALES_RETURN')
        self.assertBalanced(entry)
        self.assertEqual(voucher_lines(entry), {w.inventory.code: (cost, D('0')), w.cogs.code: (D('0'), cost)})
        self.assertEqual(InventoryStockLedger.objects.get(sales_return=sales_return).journal_entry, entry)
        d_line.refresh_from_db()
        self.assertEqual(d_line.returned_quantity, D('1'))
        # The billed part raises a draft credit note at the invoice price.
        note = sales_return.credit_note
        self.assertEqual((note.status, note.reason, note.invoice, note.grand_total),
                         (NoteStatus.DRAFT, CreditNoteReason.RETURN, invoice, D('575')))
        self.assertEqual(note.lines.get().return_line, sales_return.lines.get())
        # Only three are left to take back against the invoice.
        self.assertEqual(rs.returnable_lines(delivery, invoice)[0]['returnable'], D('3'))
        with self.assertRaisesMessage(ValidationError, 'follows its return'):
            ns.save_credit_note(note, {'lines': []}, w.employee)

    def test_damaged_goods_go_to_quarantine_and_reversal_undoes_everything(self):
        w = self.w
        delivery, invoice = self.invoiced()
        d_line = delivery.lines.get()
        sales_return = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '2',
                                                                'condition': 'DAMAGED'}], {'invoice': invoice})
        sales_return = rs.receive(sales_return, w.employee)
        self.assertEqual(self.available(StockStatus.QUARANTINE), D('2'))
        with self.assertRaisesMessage(ValidationError, 'reason'):
            rs.reverse(sales_return, w.employee, ' ')
        sales_return = rs.reverse(sales_return, w.employee, 'Wrong customer')
        self.assertEqual(sales_return.status, ReturnStatus.REVERSED)
        self.assertEqual(self.available(StockStatus.QUARANTINE), D('0'))
        d_line.refresh_from_db()
        self.assertEqual(d_line.returned_quantity, D('0'))
        self.assertEqual(CreditNote.objects.get(sales_return=sales_return).status, NoteStatus.CANCELLED)
        with self.assertRaisesMessage(ValidationError, 'Only a received'):
            rs.reverse(sales_return, w.employee, 'again')

    def test_reversal_refused_while_its_credit_note_is_posted(self):
        w = self.w
        delivery, invoice = self.invoiced()
        sales_return = rs.receive(rs.create_return(delivery, w.employee, [
            {'delivery_line': delivery.lines.get().pk, 'quantity': '1'}], {'invoice': invoice}), w.employee)
        self.post_note(sales_return.credit_note)
        with self.assertRaisesMessage(ValidationError, 'Reverse it first'):
            rs.reverse(sales_return, w.employee, 'x')

    def test_unbilled_return_stops_the_goods_being_invoiced(self):
        w = self.w
        order, delivery = self.delivered(deliver='4')
        d_line = delivery.lines.get()
        self.assertEqual(rs.returnable_lines(delivery)[0]['returnable'], D('4'))
        sales_return = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '3'}])
        self.assertEqual(inv.delivery_line_left(d_line), D('1'))
        with self.assertRaisesMessage(ValidationError, 'not invoiced'):
            rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '2'}])
        sales_return = rs.receive(sales_return, w.employee)
        self.assertFalse(hasattr(sales_return, 'credit_note') and sales_return.credit_note)
        invoice = inv.create_from_deliveries([delivery], w.employee)
        self.assertEqual(invoice.lines.get().quantity, D('1'))
        # A cancelled invoice frees the last unit to come back unbilled.
        inv.cancel_invoice(invoice, w.employee)
        draft = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '1'}],
                                 {'reason': 'x'})
        self.assertEqual(draft.status, ReturnStatus.DRAFT)

    def test_validation(self):
        w = self.w
        delivery, invoice = self.invoiced()
        d_line = delivery.lines.get()
        line = {'delivery_line': d_line.pk, 'quantity': '1'}
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            rs.create_return(delivery, w.employee, [])
        with self.assertRaisesMessage(ValidationError, 'above zero'):
            rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '0'}],
                             {'invoice': invoice})
        with self.assertRaisesMessage(ValidationError, 'twice'):
            rs.create_return(delivery, w.employee, [line, line], {'invoice': invoice})
        with self.assertRaisesMessage(ValidationError, 'not on'):
            rs.create_return(delivery, w.employee, [{'delivery_line': invoice.pk, 'quantity': '1'}])
        with self.assertRaisesMessage(ValidationError, 'condition'):
            rs.create_return(delivery, w.employee, [{**line, 'condition': 'LOST'}], {'invoice': invoice})
        with self.assertRaisesMessage(ValidationError, 'serial'):
            rs.create_return(delivery, w.employee, [{**line, 'serial_numbers': ['X1']}], {'invoice': invoice})
        with self.assertRaisesMessage(ValidationError, 'invoiced on'):
            rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '5'}],
                             {'invoice': invoice})
        other_delivery, other_invoice = self.invoiced('2')
        with self.assertRaisesMessage(ValidationError, 'does not bill'):
            rs.create_return(delivery, w.employee, [line], {'invoice': other_invoice})
        other_invoice = inv.reverse_invoice(other_invoice, w.employee, 'x')
        other_line = {'delivery_line': other_delivery.lines.get().pk, 'quantity': '1'}
        with self.assertRaisesMessage(ValidationError, 'not posted'):
            rs.create_return(other_delivery, w.employee, [other_line], {'invoice': other_invoice})
        draft_delivery = self.deliver(self.open_order('2'), '1', dispatch=False)
        with self.assertRaisesMessage(ValidationError, 'not been dispatched'):
            rs.create_return(draft_delivery, w.employee, [line])

    def test_update_cancel_and_warehouse(self):
        w = self.w
        delivery, invoice = self.invoiced()
        d_line = delivery.lines.get()
        sales_return = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '1'}],
                                        {'invoice': invoice, 'warehouse': w.warehouse})
        sales_return = rs.update_return(sales_return, w.employee, {'reason': 'Changed'},
                                        [{'delivery_line': d_line.pk, 'quantity': '2'}])
        self.assertEqual((sales_return.reason, sales_return.lines.get().quantity), ('Changed', D('2')))
        with self.assertRaisesMessage(ValidationError, 'another company'):
            rs.update_return(sales_return, w.employee, {'warehouse': self._foreign_warehouse()})
        rs.cancel(sales_return, w.employee, 'No longer')
        with self.assertRaisesMessage(ValidationError, 'Only a draft return can be changed'):
            rs.update_return(sales_return, w.employee, {})
        with self.assertRaisesMessage(ValidationError, 'Only a draft return can be cancelled'):
            rs.cancel(sales_return, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only a draft return can be received'):
            rs.receive(sales_return, w.employee)
        empty = rs.create_return(delivery, w.employee, [{'delivery_line': d_line.pk, 'quantity': '1'}],
                                 {'invoice': invoice})
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            rs.receive(empty, w.employee)
        rows = rs.customer_returns(self.customer)
        self.assertEqual(len(rows), 2)
        self.assertIn('returns', [s['key'] for s in customer_overview(self.customer)['sections']])

    def _foreign_warehouse(self):
        from inventory_management.warehouse_management.models import Warehouse
        return Warehouse.objects.create(code='SL01-FOREIGN', name='Foreign')

    def test_invoice_reversal_blocked_by_returns_and_notes(self):
        w = self.w
        delivery, invoice = self.invoiced()
        rs.create_return(delivery, w.employee, [{'delivery_line': delivery.lines.get().pk, 'quantity': '1'}],
                         {'invoice': invoice})
        with self.assertRaisesMessage(ValidationError, 'raised against this invoice'):
            inv.reverse_invoice(invoice, w.employee, 'x')


class CreditNoteTests(ReturnsTestBase):

    def test_credit_note_posts_contra_revenue_and_settles_invoice(self):
        w = self.w
        delivery, invoice = self.invoiced()                    # 2000 + 300 VAT
        note = ns.credit_note_from_invoice(invoice, w.employee, [{'invoice_line': invoice.lines.get().pk,
                                                                  'quantity': '2'}],
                                           {'reason': CreditNoteReason.PRICE_ADJUSTMENT})
        self.assertTrue(note.note_no.startswith('SLS-CN-'))
        self.assertEqual((note.net_amount, note.tax_amount, note.grand_total), (D('1000'), D('150'), D('1150')))
        note = self.post_note(note)
        self.assertEqual((note.status, note.approved_by), (NoteStatus.POSTED, w.approver))
        entry = note.journal_entry
        self.assertEqual(entry.system_source, 'SALES_CREDIT_NOTE')
        self.assertBalanced(entry)
        self.assertEqual(voucher_lines(entry), {w.ar.code: (D('0'), D('1150')), w.returns.code: (D('1000'), D('0')),
                                                w.output_vat.code: (D('150'), D('0'))})
        self.assertEqual(entry.lines.get(account=w.ar).subsidiary_entity_type, 'CUSTOMER')
        # Applied to its invoice: same AR account, same rate → no voucher.
        settlement = note.settlements.get()
        self.assertEqual((settlement.source, settlement.amount, settlement.journal_entry),
                         (SettlementSource.CREDIT_NOTE, D('1150'), None))
        invoice.refresh_from_db()
        self.assertEqual((invoice.settled_amount, invoice.payment_status), (D('1150'), 'PARTIALLY_PAID'))
        self.assertEqual((note.applied_amount, note.unapplied_amount), (D('1150'), D('0')))
        self.assertEqual(self.ar_balance(), D('1150'))
        self.assertEqual(ns.credit_room(invoice), D('1150'))

    def test_excess_credit_stays_unapplied_and_auto_matches_another_invoice(self):
        w = self.w
        delivery, invoice = self.invoiced()                    # 2300
        receipt = self.receipt('2000')
        ss.allocate(self.customer, self.item(invoice), receipt, '2000', w.employee)
        note = self.post_note(ns.credit_note_from_invoice(invoice, w.employee))     # 2300 credit, 300 open
        self.assertEqual((note.applied_amount, note.unapplied_amount), (D('300'), D('2000')))
        self.assertEqual([n.pk for n in ss.note_credits(self.customer)], [note.pk])
        _, second = self.invoiced('2')                         # 1150
        plan = ss.auto_match(self.customer)
        self.assertEqual([(r['source'], r['amount']) for r in plan], [('credit_note', D('1150'))])
        ss.auto_match(self.customer, w.employee, apply=True)
        second.refresh_from_db()
        note.refresh_from_db()
        self.assertEqual((second.payment_status, note.unapplied_amount), ('PAID', D('850')))
        # Reversing the note undoes both applications.
        with self.assertRaisesMessage(ValidationError, 'reason'):
            ns.reverse_credit_note(note, w.employee, '')
        note = ns.reverse_credit_note(note, w.employee, 'Issued in error')
        self.assertEqual((note.status, note.applied_amount), (NoteStatus.REVERSED, D('0')))
        second.refresh_from_db()
        self.assertEqual(second.payment_status, 'UNPAID')
        with self.assertRaisesMessage(ValidationError, 'Only a posted'):
            ns.reverse_credit_note(note, w.employee, 'x')

    def test_free_standing_rebate_and_manual_application(self):
        w = self.w
        _, invoice = self.invoiced()
        note = ns.save_credit_note(CreditNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY, 'reason': CreditNoteReason.REBATE,
            'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('100'), 'tax_code': None}]},
            w.employee)
        self.assertIsNone(note.invoice)
        note = self.post_note(note)
        self.assertEqual((note.applied_amount, note.unapplied_amount), (D('0'), D('100')))
        item = self.item(invoice)
        with self.assertRaisesMessage(ValidationError, 'left to set off'):
            ss.apply_credit_note(self.customer, item, note, '101', w.employee)
        settlement = ss.apply_credit_note(self.customer, item, note, '100', w.employee)
        self.assertIsNone(settlement.journal_entry)
        ss.unallocate(settlement, w.employee, 'oops')
        note.refresh_from_db()
        self.assertEqual(note.applied_amount, D('0'))
        draft = ns.save_credit_note(CreditNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('10')}]}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'not posted'):
            ss.apply_credit_note(self.customer, item, draft, '1', w.employee)

    def test_limits_and_lifecycle(self):
        w = self.w
        _, invoice = self.invoiced()
        line = invoice.lines.get()
        with self.assertRaisesMessage(ValidationError, 'left to credit'):
            ns.save_credit_note(CreditNote(company=w.company), {
                'invoice': invoice, 'document_date': TODAY,
                'lines': [{'item': w.cement, 'quantity': D('10'), 'unit_price': D('500'), 'invoice_line': line}]},
                w.employee)
        note = ns.credit_note_from_invoice(invoice, w.employee, header={'reason': CreditNoteReason.RETURN})
        with self.assertRaisesMessage(ValidationError, 'Nothing on this invoice'):
            ns.credit_note_from_invoice(invoice, w.employee, header={'reason': CreditNoteReason.RETURN})
        self.assertEqual(ns.creditable_lines(invoice)[0]['left'], D('0'))
        _, other = self.invoiced('2')
        with self.assertRaisesMessage(ValidationError, 'not on the credited invoice'):
            ns.save_credit_note(note, {'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('1'),
                                                  'invoice_line': other.lines.get()}]}, w.employee)
        # Reject → edit → resubmit → cancel is refused once posted.
        with patch(NOTE_SUBMIT):
            ns.submit_credit_note(note, w.employee)
        with self.assertRaisesMessage(ValidationError, 'pending approval'):
            ns.submit_credit_note(note, w.employee)
        with patch(NOTE_REJECTION, return_value=(w.approver, 'Too much')):
            ns.CreditNoteApprovalHandler.post_rejection_logic(note.pk)
        note.refresh_from_db()
        self.assertEqual((note.status, note.rejection_reason), (NoteStatus.REJECTED, 'Too much'))
        self.assertEqual(ns.CreditNoteApprovalHandler.get_main_status(note.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            ns.CreditNoteApprovalHandler.post_rejection_logic(note.pk)
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            ns.approve_credit_note(note)
        note = self.post_note(note)
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            ns.save_credit_note(note, {}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only a draft or rejected'):
            ns.cancel_credit_note(note, w.employee)
        empty = ns.save_credit_note(CreditNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('1')}]}, w.employee)
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            ns.submit_credit_note(empty, w.employee)
        ns.cancel_credit_note(empty, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'Choose the customer'):
            ns.save_credit_note(CreditNote(company=w.company), {'document_date': TODAY}, w.employee)
        self.assertIn('notes', [s['key'] for s in customer_overview(self.customer)['sections']])

    def test_note_against_invoice_of_another_customer_is_refused(self):
        w = self.w
        _, invoice = self.invoiced()
        other = self.customer.__class__.objects.create(company=w.company, customer_name='Other Co',
                                                       customer_type='EXTERNAL')
        note = CreditNote(company=w.company, customer=other, document_date=TODAY, invoice=invoice)
        with self.assertRaisesMessage(ValidationError, 'another customer'):
            ns._check_invoice(note)


class DebitNoteTests(ReturnsTestBase):

    def test_debit_note_is_an_open_item(self):
        w = self.w
        _, invoice = self.invoiced()
        note = ns.save_debit_note(DebitNote(company=w.company), {
            'invoice': invoice, 'document_date': TODAY, 'reason': 'ADDITIONAL_CHARGE',
            'lines': [{'item': w.pumping, 'quantity': D('2'), 'unit_price': D('250')}]}, w.employee)
        self.assertEqual(note.customer, self.customer)
        self.assertTrue(note.note_no.startswith('SLS-DBN-'))
        note = self.post_note(note)
        entry = note.journal_entry
        self.assertEqual(entry.system_source, 'SALES_DEBIT_NOTE')
        self.assertBalanced(entry)
        self.assertEqual(entry.lines.get(account=w.ar).debit, note.grand_total)
        self.assertEqual(entry.lines.get(account=w.service_revenue).credit, D('500'))
        kinds = [i.kind for i in ss.open_items(self.customer)]
        self.assertEqual(sorted(kinds), ['debit_note', 'invoice'])
        item = ss.find_item(self.customer, 'debit_note', note.pk)
        receipt = self.receipt(str(note.grand_total))
        settlement = ss.allocate(self.customer, item, receipt, note.grand_total, w.employee)
        note.refresh_from_db()
        self.assertEqual((note.settled_amount, note.open_amount), (note.grand_total, D('0')))
        with self.assertRaisesMessage(ValidationError, 'Unallocate them first'):
            ns.reverse_debit_note(note, w.employee, 'x')
        ss.unallocate(settlement, w.employee)
        note.refresh_from_db()
        self.assertEqual(note.settled_amount, D('0'))
        with self.assertRaisesMessage(ValidationError, 'reason'):
            ns.reverse_debit_note(note, w.employee, '')
        note = ns.reverse_debit_note(note, w.employee, 'Charged twice')
        self.assertEqual(note.status, NoteStatus.REVERSED)
        with self.assertRaisesMessage(ValidationError, 'Only a posted'):
            ns.reverse_debit_note(note, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'debit note is not an open item'):
            ss.find_item(self.customer, 'debit_note', note.pk)

    def test_debit_note_lifecycle(self):
        w = self.w
        note = ns.save_debit_note(DebitNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('100')}]}, w.employee)
        with patch(NOTE_SUBMIT):
            ns.submit_debit_note(note, w.employee)
        with self.assertRaisesMessage(ValidationError, 'pending approval'):
            ns.submit_debit_note(note, w.employee)
        with patch(NOTE_REJECTION, return_value=(w.approver, 'No')):
            ns.DebitNoteApprovalHandler.post_rejection_logic(note.pk)
        self.assertEqual(ns.DebitNoteApprovalHandler.get_main_status(note.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            ns.approve_debit_note(note)
        ns.cancel_debit_note(note, w.employee, 'x')
        note.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            ns.save_debit_note(note, {}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Choose the customer'):
            ns.save_debit_note(DebitNote(company=w.company), {'document_date': TODAY}, w.employee)
        empty = ns.save_debit_note(DebitNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('1')}]}, w.employee)
        empty.lines.all().delete()
        with self.assertRaisesMessage(ValidationError, 'at least one line'):
            ns.submit_debit_note(empty, w.employee)
        self.assertEqual(len(ns.customer_notes(self.customer)), 2)


class WriteOffTests(ReturnsTestBase):

    def test_write_off_takes_debt_off_ar(self):
        w = self.w
        _, invoice = self.invoiced()
        write_off = wos.save_write_off(ARWriteOff(company=w.company), {
            'customer': self.customer, 'target': {'kind': 'invoice', 'id': str(invoice.pk)}, 'amount': '300',
            'reason': 'SMALL_BALANCE'}, w.employee)
        self.assertTrue(write_off.document_no.startswith('SLS-WO-'))
        with self.assertRaisesMessage(ValidationError, 'someone other'):
            wos.post_write_off(write_off, w.employee)
        write_off = wos.post_write_off(write_off, w.approver)
        entry = write_off.journal_entry
        self.assertEqual(entry.system_source, 'AR_WRITE_OFF')
        self.assertEqual(voucher_lines(entry), {w.bad_debt.code: (D('300'), D('0')), w.ar.code: (D('0'), D('300'))})
        invoice.refresh_from_db()
        self.assertEqual(invoice.settled_amount, D('300'))
        settlement = write_off.settlements.get()
        with self.assertRaisesMessage(ValidationError, 'Reverse the write-off'):
            ss.unallocate(settlement, w.employee)
        self.assertEqual(ss.settlements_for(invoice)[0]['reference'], write_off.document_no)
        with self.assertRaisesMessage(ValidationError, 'Only a draft write-off can be posted'):
            wos.post_write_off(write_off, w.approver)
        with self.assertRaisesMessage(ValidationError, 'reason'):
            wos.reverse_write_off(write_off, w.employee, '')
        write_off = wos.reverse_write_off(write_off, w.employee, 'Customer paid')
        invoice.refresh_from_db()
        self.assertEqual((write_off.status, invoice.settled_amount), (WriteOffStatus.REVERSED, D('0')))
        with self.assertRaisesMessage(ValidationError, 'Only a posted'):
            wos.reverse_write_off(write_off, w.employee, 'x')
        self.assertEqual(wos.write_off_dict(write_off)['kind'], 'invoice')

    def test_validation_and_cancel(self):
        w = self.w
        _, invoice = self.invoiced()
        target = {'kind': 'invoice', 'id': str(invoice.pk)}
        with self.assertRaisesMessage(ValidationError, 'only'):
            wos.save_write_off(ARWriteOff(company=w.company), {
                'customer': self.customer, 'target': target, 'amount': '9999'}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Choose the invoice'):
            wos.save_write_off(ARWriteOff(company=w.company), {'customer': self.customer, 'amount': '1'}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Choose the customer'):
            wos.save_write_off(ARWriteOff(company=w.company), {'amount': '1'}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Choose why'):
            wos.save_write_off(ARWriteOff(company=w.company), {'customer': self.customer, 'target': target,
                                                               'amount': '1', 'reason': 'BORED'}, w.employee)
        write_off = wos.save_write_off(ARWriteOff(company=w.company), {
            'customer': self.customer, 'target': target, 'amount': '10'}, w.employee)
        write_off = wos.save_write_off(write_off, {'amount': '20', 'notes': 'n'}, w.employee)
        self.assertEqual(write_off.amount, D('20'))
        wos.cancel_write_off(write_off, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only a draft write-off can be changed'):
            wos.save_write_off(write_off, {}, w.employee)
        with self.assertRaisesMessage(ValidationError, 'Only a draft write-off can be cancelled'):
            wos.cancel_write_off(write_off, w.employee)


class ReceiptOpenAmountTests(ReturnsTestBase):
    """F-4: a receipt cannot be allocated beyond what its target still owes."""

    def _allocate(self, receipt, target, amount):
        return ReceiptAllocation.objects.create(
            receipt=receipt, target_content_type=ContentType.objects.get_for_model(target),
            target_object_id=str(target.pk), reference=str(target), allocated_amount=D(amount))

    def test_invoice_allocation_is_capped_at_its_open_amount(self):
        _, invoice = self.invoiced()                           # 2300
        receipt = self.receipt('5000', status='DRAFT')
        self._allocate(receipt, invoice, '2300')
        ReceiptService()._validate_allocations(receipt)
        self._allocate(receipt, invoice, '1')
        with self.assertRaisesMessage(ValidationError, 'has only 2,300.00 open'):
            ReceiptService()._validate_allocations(receipt)

    def test_other_receipts_and_settlements_count(self):
        w = self.w
        _, invoice = self.invoiced()
        first = self.receipt('1000', status='DRAFT')
        self._allocate(first, invoice, '1000')
        ss.allocate(self.customer, self.item(invoice), self.receipt('300'), '300', w.employee)
        second = self.receipt('2000', status='DRAFT')
        self._allocate(second, invoice, '1001')
        with self.assertRaisesMessage(ValidationError, 'has only 1,000.00 open'):
            ReceiptService()._validate_allocations(second)
        # A reversed invoice owes nothing.
        third = self.receipt('10', status='DRAFT')
        other_delivery, other = self.invoiced('1')
        self._allocate(third, other, '1')
        inv.reverse_invoice(other, w.employee, 'x')
        with self.assertRaisesMessage(ValidationError, 'has only 0.00 open'):
            ReceiptService()._validate_allocations(third)

    def test_unknown_targets_and_deleted_targets(self):
        _, invoice = self.invoiced()
        receipt = self.receipt('200', status='DRAFT')
        self._allocate(receipt, self.customer, '100')          # unregistered type: unchecked
        ReceiptService()._validate_allocations(receipt)
        ReceiptAllocation.objects.create(
            receipt=receipt, target_content_type=ContentType.objects.get_for_model(invoice),
            target_object_id='00000000-0000-0000-0000-000000000000', reference='Gone', allocated_amount=D('1'))
        with self.assertRaisesMessage(ValidationError, 'no longer exists'):
            ReceiptService()._validate_allocations(receipt)

    def test_debit_note_target(self):
        w = self.w
        note = ns.save_debit_note(DebitNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.pumping, 'quantity': D('1'), 'unit_price': D('100')}]}, w.employee)
        receipt = self.receipt('100', status='DRAFT')
        self._allocate(receipt, note, '1')
        with self.assertRaisesMessage(ValidationError, 'has only 0.00 open'):
            ReceiptService()._validate_allocations(receipt)


class IPCAndEdgeTests(ReturnsTestBase):

    def _ipc(self, tagged=True):
        from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
        from project_management.models import Project
        from project_management.planning_and_forecasting.models.construction_billing import InterimPaymentCertificate
        from project_management.planning_and_forecasting.models.construction_contract import Contract
        w = self.w
        n = InterimPaymentCertificate.objects.count() + 1
        project = Project.objects.create(project_code=f'SLS-PRJ-RT{n}', project_name='Bridge')
        contract = Contract.objects.create(company=w.company, project=project, contract_no=f'CON-R{n}',
                                           title='Bridge', customer=self.customer)
        ipc = InterimPaymentCertificate.objects.create(company=w.company, contract=contract, ipc_no='1',
                                                       net_certified_amount=D('5000'), period_to=TODAY)
        ar = {'account': w.ar, 'debit': D('5000')}
        if tagged:
            ar['subsidiary_entity'] = customer_entity(self.customer)
        ipc.journal_entry = build_system_voucher(
            company=w.company, journal=w.sales_journal, date=TODAY, source='IPC', document=ipc,
            lines=[ar, {'account': w.revenue, 'credit': D('5000')}])
        ipc.save(update_fields=['journal_entry'])
        return ipc

    def test_ipc_receipt_allocation_counts_write_offs_and_other_receipts(self):
        w = self.w
        ipc = self._ipc()
        first = self.receipt('2000', status='DRAFT')
        ReceiptAllocation.objects.create(
            receipt=first, target_content_type=ContentType.objects.get_for_model(ipc),
            target_object_id=str(ipc.pk), reference='IPC 1', allocated_amount=D('2000'))
        write_off = wos.save_write_off(ARWriteOff(company=w.company), {
            'customer': self.customer, 'target': {'kind': 'ipc', 'id': str(ipc.pk)}, 'amount': '1000'}, w.employee)
        wos.post_write_off(write_off, w.approver)
        self.assertEqual(wos.write_off_dict(write_off)['kind'], 'ipc')
        second = self.receipt('5000', status='DRAFT')
        ReceiptAllocation.objects.create(
            receipt=second, target_content_type=ContentType.objects.get_for_model(ipc),
            target_object_id=str(ipc.pk), reference='IPC 1', allocated_amount=D('2001'))
        with self.assertRaisesMessage(ValidationError, 'has only 2,000.00 open'):
            ReceiptService()._validate_allocations(second)
        self.assertIsNone(ss.ipc_open_for_receipt(self._ipc(tagged=False), second))
        unposted = self._ipc()
        unposted.journal_entry.status = 'DRAFT'
        unposted.journal_entry.save(update_fields=['status'])
        self.assertIsNone(ss.ipc_open_for_receipt(unposted, second))

    def test_credit_note_of_another_customer_or_currency_is_refused(self):
        from accounting.models import Currency
        w = self.w
        _, invoice = self.invoiced()
        note = self.post_note(ns.save_credit_note(CreditNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('100'), 'tax_code': None}]},
            w.employee))
        other = self.customer.__class__.objects.create(company=w.company, customer_name='Other Co',
                                                       customer_type='EXTERNAL')
        with self.assertRaisesMessage(ValidationError, "is not Other Co's"):
            ss.apply_credit_note(other, self.item(invoice), note, '1', w.employee)
        usd = Currency.objects.create(company=w.company, code='USD', name='Dollar', symbol='$', precision=2)
        CreditNote.objects.filter(pk=note.pk).update(currency=usd)
        with self.assertRaisesMessage(ValidationError, 'is in USD'):
            ss.apply_credit_note(self.customer, self.item(invoice), note, '1', w.employee)


class ReturnsAPITests(APIMixin, ReturnsTestBase):
    R = '/api/sales/returns/'
    C = '/api/sales/credit-notes/'
    DN = '/api/sales/debit-notes/'
    WO = '/api/sales/write-offs/'
    COL = '/api/sales/collections/'

    def test_returns_over_http(self):
        w = self.w
        delivery, invoice = self.invoiced()
        d_line = delivery.lines.get()
        r = self.client.get(f'{self.R}lookups/', {'company': w.company.pk})
        self.assertEqual((r.status_code, len(r.data['data']['conditions'])), (200, 2), r.data)
        r = self.client.get(f'{self.R}returnable-lines/', {'delivery': delivery.pk, 'invoice': invoice.pk})
        self.assertEqual(r.data['data'][0]['returnable'], D('4'))
        body = {'delivery': str(delivery.pk), 'invoice': str(invoice.pk), 'warehouse': str(w.warehouse.pk),
                'reason': 'Torn', 'lines': [{'delivery_line': str(d_line.pk), 'quantity': '1'}]}
        r = self.client.post(f'{self.R}create/', body, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        r = self.client.put(f'{self.R}{pk}/update/', {'reason': 'Torn bags', 'lines': [
            {'delivery_line': str(d_line.pk), 'quantity': '2', 'condition': 'DAMAGED'}]}, format='json')
        self.assertEqual((r.status_code, r.data['data']['reason']), (200, 'Torn bags'), r.data)
        r = self.client.post(f'{self.R}{pk}/receive/', format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'RECEIVED'), r.data)
        self.assertIsNotNone(r.data['data']['credit_note'])
        self.assertIsNotNone(r.data['data']['voucher_no'])
        r = self.client.get(f'{self.R}fetch/', {'company': w.company.pk, 'search': 'SR', 'status': 'RECEIVED',
                                                'date_from': str(TODAY), 'date_to': str(TODAY)})
        self.assertEqual(len(r.data['results']), 1)
        self.assertEqual(self.client.get(f'{self.R}{pk}/detail/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.R}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.R}get-model-history/').status_code, 200)
        r = self.client.post(f'{self.R}{pk}/reverse/', {'reason': 'Error'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'REVERSED'), r.data)
        r = self.client.post(f'{self.R}create/', body, format='json')
        pk = r.data['data']['id']
        self.assertEqual(self.client.post(f'{self.R}{pk}/cancel/', {'reason': 'x'}, format='json').status_code, 200)
        r = self.client.post(f'{self.R}create/', body, format='json')
        self.assertEqual(self.client.delete(f'{self.R}{r.data["data"]["id"]}/delete/').status_code, 200)
        self.assertEqual(self.client.post(f'{self.R}create/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.get(f'{self.R}x/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.R}returnable-lines/').status_code, 400)
        self.assertEqual(self.client.get(f'{self.R}lookups/', {'company': 'x'}).status_code, 400)

    def test_notes_over_http(self):
        w = self.w
        _, invoice = self.invoiced()
        r = self.client.get(f'{self.C}lookups/', {'company': w.company.pk})
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.get(f'{self.C}creditable-lines/', {'invoice': invoice.pk})
        self.assertEqual(r.data['data']['room'], D('2300'))
        r = self.client.post(f'{self.C}from-invoice/', {'invoice': str(invoice.pk), 'reason': 'PRICE_ADJUSTMENT',
                                                        'document_date': str(TODAY), 'lines': [
                {'invoice_line': str(invoice.lines.get().pk), 'quantity': '1'}]}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        r = self.client.put(f'{self.C}{pk}/update/', {'notes': 'Agreed on call'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        with patch(NOTE_SUBMIT):
            r = self.client.post(f'{self.C}{pk}/submit-approval/', format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'PENDING_APPROVAL'), r.data)
        r = self.client.post(f'{self.C}create/', {
            'company': str(w.company.pk), 'customer': str(self.customer.pk), 'document_date': str(TODAY),
            'reason': 'REBATE', 'lines': [{'item': str(w.cement.pk), 'quantity': '1', 'unit_price': '10'}]},
            format='json')
        self.assertEqual(r.status_code, 201, r.data)
        other = r.data['data']['id']
        self.assertEqual(self.client.post(f'{self.C}{other}/cancel/', {'reason': 'x'}, format='json').status_code,
                         200)
        self.assertEqual(self.client.post(f'{self.C}{other}/reverse/', {'reason': 'x'}, format='json').status_code,
                         400)
        r = self.client.get(f'{self.C}fetch/', {'company': w.company.pk})
        self.assertEqual(r.status_code, 200)
        for path in (f'{self.C}{pk}/detail/', f'{self.C}{pk}/get-history/', f'{self.C}get-model-history/'):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get(f'{self.C}x/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.C}creditable-lines/').status_code, 400)
        self.assertEqual(self.client.post(f'{self.C}from-invoice/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.get(f'{self.C}lookups/', {'company': 'x'}).status_code, 400)
        r = self.client.post(f'{self.C}create/', {
            'company': str(w.company.pk), 'customer': str(self.customer.pk), 'document_date': str(TODAY),
            'lines': [{'item': str(w.cement.pk), 'quantity': '1', 'unit_price': '10'}]}, format='json')
        self.assertEqual(self.client.delete(f'{self.C}{r.data["data"]["id"]}/delete/').status_code, 200)

        # Debit notes
        r = self.client.get(f'{self.DN}lookups/', {'company': w.company.pk})
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(f'{self.DN}create/', {
            'company': str(w.company.pk), 'invoice': str(invoice.pk), 'document_date': str(TODAY),
            'reason': 'ADDITIONAL_CHARGE', 'lines': [{'item': str(w.pumping.pk), 'quantity': '1',
                                                      'unit_price': '100'}]}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        dn = r.data['data']['id']
        self.assertEqual(self.client.put(f'{self.DN}{dn}/update/', {'notes': 'x'}, format='json').status_code, 200)
        with patch(NOTE_SUBMIT):
            r = self.client.post(f'{self.DN}{dn}/submit-approval/', format='json')
        self.assertEqual(r.status_code, 200, r.data)
        with patch(NOTE_APPROVER, return_value=w.approver):
            ns.DebitNoteApprovalHandler.post_approval_logic(dn)
        r = self.client.post(f'{self.DN}{dn}/reverse/', {'reason': 'x'}, format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'REVERSED'), r.data)
        for path in (f'{self.DN}fetch/?company={w.company.pk}', f'{self.DN}{dn}/detail/',
                     f'{self.DN}{dn}/get-history/', f'{self.DN}get-model-history/'):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get(f'{self.DN}x/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.DN}lookups/', {'company': 'x'}).status_code, 400)
        r = self.client.post(f'{self.DN}create/', {
            'company': str(w.company.pk), 'customer': str(self.customer.pk), 'document_date': str(TODAY),
            'lines': [{'item': str(w.pumping.pk), 'quantity': '1', 'unit_price': '1'}]}, format='json')
        dn = r.data['data']['id']
        self.assertEqual(self.client.post(f'{self.DN}{dn}/cancel/', {}, format='json').status_code, 200)
        r = self.client.post(f'{self.DN}create/', {
            'company': str(w.company.pk), 'customer': str(self.customer.pk), 'document_date': str(TODAY),
            'lines': [{'item': str(w.pumping.pk), 'quantity': '1', 'unit_price': '1'}]}, format='json')
        self.assertEqual(self.client.delete(f'{self.DN}{r.data["data"]["id"]}/delete/').status_code, 200)

    def test_collections_credit_notes_and_write_offs_over_http(self):
        w = self.w
        _, invoice = self.invoiced()
        note = self.post_note(ns.save_credit_note(CreditNote(company=w.company), {
            'customer': self.customer, 'document_date': TODAY,
            'lines': [{'item': w.cement, 'quantity': D('1'), 'unit_price': D('100'), 'tax_code': None}]},
            w.employee))
        r = self.client.get(f'{self.COL}customer/', {'customer': self.customer.pk})
        self.assertEqual(len(r.data['data']['note_credits']), 1)
        r = self.client.post(f'{self.COL}allocate/', {'customer': str(self.customer.pk), 'kind': 'invoice',
                                                     'target': str(invoice.pk), 'credit_note': str(note.pk),
                                                     'amount': '100'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['data']['settlements'][0]['reference'], note.note_no)
        r = self.client.post(f'{self.COL}allocate/', {'customer': str(self.customer.pk), 'target': str(invoice.pk),
                                                     'credit_note': '00000000-0000-0000-0000-000000000000',
                                                     'amount': '1'}, format='json')
        self.assertEqual(r.status_code, 400)

        r = self.client.get(f'{self.WO}lookups/')
        self.assertEqual((r.status_code, len(r.data['data']['reasons'])), (200, 2), r.data)
        body = {'company': str(w.company.pk), 'customer': str(self.customer.pk), 'amount': '50',
                'target': {'kind': 'invoice', 'id': str(invoice.pk)}, 'reason': 'SMALL_BALANCE',
                'write_off_date': str(TODAY)}
        r = self.client.post(f'{self.WO}create/', body, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['data']['id']
        r = self.client.put(f'{self.WO}{pk}/update/', {'amount': '60'}, format='json')
        self.assertEqual(r.data['data']['amount'], D('60'))
        r = self.client.post(f'{self.WO}{pk}/post/', format='json')
        self.assertEqual(r.status_code, 400)                    # same person who raised it
        ARWriteOff.objects.filter(pk=pk).update(created_by=w.approver)
        r = self.client.post(f'{self.WO}{pk}/post/', format='json')
        self.assertEqual((r.status_code, r.data['data']['status']), (200, 'POSTED'), r.data)
        r = self.client.get(f'{self.WO}fetch/', {'company': w.company.pk, 'status': 'POSTED', 'search': 'WO'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(f'{self.WO}{pk}/detail/').status_code, 200)
        r = self.client.post(f'{self.WO}{pk}/reverse/', {'reason': 'x'}, format='json')
        self.assertEqual(r.data['data']['status'], 'REVERSED')
        r = self.client.post(f'{self.WO}create/', body, format='json')
        self.assertEqual(self.client.post(f'{self.WO}{r.data["data"]["id"]}/cancel/').status_code, 200)
        self.assertEqual(self.client.post(f'{self.WO}create/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.get(f'{self.WO}x/detail/').status_code, 404)
        self.assertEqual(self.client.get(f'{self.WO}{pk}/get-history/').status_code, 200)
        self.assertEqual(self.client.get(f'{self.WO}get-model-history/').status_code, 200)
        with patch('permission_manager.utils.has_permission', side_effect=RuntimeError('down')):
            self.assertEqual(self.client.get(f'{self.WO}lookups/').status_code, 400)
        with patch('sales.receivables.views.ARWriteOff.objects') as manager:
            manager.filter.side_effect = RuntimeError('db')
            self.assertEqual(self.client.get(f'{self.WO}fetch/').status_code, 400)

    def test_permission_gates(self):
        self.check_permission.return_value = False
        for method, path in (
                ('get', f'{self.R}fetch/'), ('post', f'{self.R}create/'), ('post', f'{self.R}x/receive/'),
                ('get', f'{self.C}fetch/'), ('post', f'{self.C}x/submit-approval/'), ('post', f'{self.C}x/reverse/'),
                ('get', f'{self.DN}fetch/'), ('post', f'{self.DN}create/'),
                ('get', f'{self.WO}fetch/'), ('post', f'{self.WO}x/post/'), ('get', f'{self.WO}x/get-history/'),
                ('get', f'{self.WO}get-model-history/')):
            self.assertEqual(getattr(self.client, method)(path).status_code, 403, path)
