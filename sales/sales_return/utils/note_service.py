"""
Credit and debit notes (O-08).

    credit_note_from_invoice   chosen invoice lines at the invoice's price (pro-rated discount)
    credit_note_from_return    the billed lines of a received return (raised automatically)
    credit_note_for_price_adjustment
                               value-only credits on invoice lines (an inter-company buyer's price claim)
    save_credit_note           create / edit (free lines for a price adjustment or rebate)
    submit_credit_note         signatory chain; approval posts Dr Sales returns / Dr Output VAT / Cr AR
                               and sets the note against its invoice
    reverse_credit_note        its settlements undone, voucher reversed/voided
    save_debit_note / submit_debit_note / reverse_debit_note
                               approval posts Dr AR / Cr Revenue / Cr Output VAT; the note is an
                               open item for Collections

A note against an invoice takes the invoice's currency and exchange rate, so setting it against
the invoice moves no FX difference.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from sales.common.document_service import validate_header, write_document
from sales.sales_invoice.models import InvoiceStatus
from sales.sales_return.models import (
    NOTE_DEAD, NOTE_EDITABLE, CreditNote, CreditNoteLine, CreditNoteReason, DebitNote, NoteStatus,
)
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

ZERO = Decimal('0')
CENT = Decimal('0.01')
CREDIT_LINE_FIELDS = ('invoice_line', 'return_line')
HEADER_FIELDS = ('document_date', 'reason', 'customer_reference', 'notes', 'terms')


def _d(value):
    return Decimal(str(value if value not in (None, '') else 0))


# ── what an invoice can still be credited for ───────────────────────────────────────────────────

def credited_quantity(invoice_line, exclude=None):
    qs = CreditNoteLine.objects.filter(invoice_line=invoice_line).exclude(note__status__in=NOTE_DEAD)
    if exclude is not None:
        qs = qs.exclude(note=exclude)
    return qs.aggregate(t=Sum('quantity'))['t'] or ZERO


def credit_room(invoice, exclude=None):
    """Invoice value not yet covered by live credit notes."""
    qs = invoice.credit_notes.exclude(status__in=NOTE_DEAD)
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return max(ZERO, invoice.grand_total - (qs.aggregate(t=Sum('grand_total'))['t'] or ZERO))


def creditable_lines(invoice):
    return [{'id': str(l.pk), 'line_no': l.line_no, 'item_name': l.item.name, 'uom_symbol': l.uom.symbol,
             'quantity': l.quantity, 'unit_price': l.unit_price, 'line_total': l.line_total,
             'credited': credited_quantity(l), 'left': max(ZERO, l.quantity - credited_quantity(l))}
            for l in invoice.lines.select_related('item', 'uom')]


def _row(invoice_line, quantity, **links):
    """An invoice line at its own price and VAT; its discount pro-rated to the quantity."""
    discount = invoice_line.line_discount + invoice_line.header_discount
    if quantity != invoice_line.quantity:
        discount = (discount * quantity / invoice_line.quantity).quantize(CENT, ROUND_HALF_UP)
    return {'item': invoice_line.item, 'uom': invoice_line.uom, 'quantity': quantity,
            'unit_price': invoice_line.unit_price, 'price_source': invoice_line.price_source,
            'price_list_id': invoice_line.price_list_id, 'discount_percent': ZERO, 'discount_amount': discount,
            'tax_code': invoice_line.tax_code, 'description': invoice_line.description,
            'invoice_line': invoice_line, **links}


def _check_invoice(note):
    invoice = note.invoice
    if invoice is None:
        return
    if invoice.customer_id != note.customer_id:
        raise ValidationError({'invoice': 'The invoice is for another customer.'})
    if invoice.status != InvoiceStatus.POSTED:
        raise ValidationError({'invoice': f'Invoice {invoice.invoice_no} is not posted.'})


def _from_invoice_header(note, invoice):
    note.invoice = invoice
    note.customer = invoice.customer
    for field in ('currency', 'exchange_rate', 'payment_term', 'salesperson', 'ship_to', 'project'):
        setattr(note, field, getattr(invoice, field))


def _apply_header(note, header):
    for field in HEADER_FIELDS:
        if field in header and header[field] is not None:
            setattr(note, field, header[field])


# ── credit notes ────────────────────────────────────────────────────────────────────────────────

def _check_credit_note(note):
    _check_invoice(note)
    for line in note.lines.select_related('invoice_line', 'item'):
        if line.invoice_line_id is None:
            continue
        if note.invoice_id is None or line.invoice_line.invoice_id != note.invoice_id:
            raise ValidationError(f'{line.item.name}: that line is not on the credited invoice.')
        if note.reason == CreditNoteReason.RETURN:
            left = line.invoice_line.quantity - credited_quantity(line.invoice_line, exclude=note)
            if line.quantity > left:
                raise ValidationError(f'{line.item.name}: only {max(ZERO, left):,.3f} is left to credit.')
    if note.invoice_id:
        room = credit_room(note.invoice, exclude=note)
        if note.grand_total > room:
            raise ValidationError(f'Invoice {note.invoice.invoice_no} has only {room:,.2f} left to credit.')


def _save_lines(note, rows, employee, can_override_discount=True):
    note.header_discount_percent = ZERO
    note.header_discount_amount = ZERO
    write_document(note, {'lines': rows}, employee, can_override_discount, CREDIT_LINE_FIELDS)
    _check_credit_note(note)
    return note


@transaction.atomic
def credit_note_from_invoice(invoice, employee, selections=None, header=None):
    """``selections`` [{invoice_line, quantity}]; default credits every line in full."""
    header = header or {}
    note = CreditNote(company=invoice.company, document_date=header.get('document_date') or timezone.localdate(),
                      reason=header.get('reason') or CreditNoteReason.OTHER, created_by=employee,
                      last_updated_by=employee)
    _from_invoice_header(note, invoice)
    _check_invoice(note)
    _apply_header(note, header)
    wanted = {str(s['invoice_line']): _d(s['quantity']) for s in selections or []}
    rows = []
    for line in invoice.lines.select_related('item', 'uom', 'tax_code'):
        if wanted and str(line.pk) not in wanted:
            continue
        quantity = wanted.get(str(line.pk), line.quantity - credited_quantity(line))
        if quantity > ZERO:
            rows.append(_row(line, quantity))
    if not rows:
        raise ValidationError('Nothing on this invoice is left to credit.')
    validate_header(note)
    note.save()
    return _save_lines(note, rows, employee)


@transaction.atomic
def credit_note_from_return(sales_return, employee):
    """The billed lines of a received return, at the invoice's prices (a DRAFT to review and submit)."""
    lines = [l for l in sales_return.lines.select_related('invoice_line__item', 'invoice_line__uom',
                                                          'invoice_line__tax_code') if l.invoice_line_id]
    if not lines:
        return None
    note = CreditNote(company=sales_return.company, document_date=sales_return.return_date,
                      reason=CreditNoteReason.RETURN, sales_return=sales_return,
                      notes=f'Goods returned on {sales_return.return_no}', created_by=employee,
                      last_updated_by=employee)
    _from_invoice_header(note, sales_return.invoice)
    validate_header(note)
    note.save()
    return _save_lines(note, [_row(l.invoice_line, l.quantity, return_line=l) for l in lines], employee)


@transaction.atomic
def credit_note_for_price_adjustment(invoice, employee, adjustments, header=None):
    """``adjustments`` [{invoice_line, amount}]: one line each, quantity 1 at ``amount`` (before VAT), the
    invoice line's VAT code — so the VAT credited is the same rate the invoice charged. A DRAFT."""
    header = header or {}
    note = CreditNote(company=invoice.company, document_date=header.get('document_date') or timezone.localdate(),
                      reason=CreditNoteReason.PRICE_ADJUSTMENT, created_by=employee, last_updated_by=employee)
    _from_invoice_header(note, invoice)
    _check_invoice(note)
    _apply_header(note, header)
    rows = []
    for adjustment in adjustments:
        line, amount = adjustment['invoice_line'], _d(adjustment['amount']).quantize(CENT, ROUND_HALF_UP)
        if line.invoice_id != invoice.pk:
            raise ValidationError(f'{line.item.name}: that line is not on invoice {invoice.invoice_no}.')
        if amount <= ZERO:
            continue
        rows.append({**_row(line, line.quantity), 'quantity': Decimal('1'), 'unit_price': amount,
                     'discount_amount': ZERO, 'price_source': 'MANUAL', 'price_list_id': None,
                     'description': f'Price adjustment: {line.item.name}'})
    if not rows:
        raise ValidationError('Nothing to credit.')
    validate_header(note)
    note.save()
    return _save_lines(note, rows, employee)


def _intercompany(hook, *args):
    from accounting.intercompany.utils import intercompany_service
    return getattr(intercompany_service, hook)(*args)


@transaction.atomic
def save_credit_note(note, data, employee, can_override_discount=False):
    """Create or edit. A note raised from a return keeps the return's lines; only its header changes."""
    if not (note._state.adding or note.is_editable):
        raise ValidationError(f'A {note.get_status_display().lower()} credit note cannot be changed.')
    invoice = data.pop('invoice', note.invoice if not note._state.adding else None)
    if note.sales_return_id and 'lines' in data:
        raise ValidationError('This credit note follows its return; change the return instead.')
    if invoice is not None and invoice.pk != note.invoice_id:
        _from_invoice_header(note, invoice)
        data.pop('customer', None)
    elif invoice is None:
        note.invoice = None
    if note.customer_id is None and data.get('customer') is None:
        raise ValidationError({'customer': 'Choose the customer.'})
    note.reason = data.pop('reason', note.reason)
    write_document(note, data, employee, can_override_discount, CREDIT_LINE_FIELDS)
    _check_credit_note(note)
    return note


def _rate(note):
    from sales.common.fx import rate_on
    if note.invoice_id:
        return note.invoice.exchange_rate
    if note.currency_id and note.exchange_rate == Decimal('1'):
        return rate_on(note.company, note.currency, note.document_date)
    return note.exchange_rate


@transaction.atomic
def submit_credit_note(note, employee):
    note = CreditNote.objects.select_for_update().get(pk=note.pk)
    if note.status not in NOTE_EDITABLE:
        raise ValidationError(f'Credit note {note.note_no} is {note.get_status_display().lower()}.')
    if not note.lines.exists():
        raise ValidationError('Add at least one line.')
    _check_credit_note(note)
    note.exchange_rate = _rate(note)
    resubmit = note.status == NoteStatus.REJECTED
    note.status, note.rejection_reason, note.last_updated_by = NoteStatus.PENDING_APPROVAL, '', employee
    note.save(update_fields=['status', 'rejection_reason', 'exchange_rate', 'last_updated_by', 'last_updated_at'])
    submit_for_signatory(note, employee, f'Credit note {note.note_no} {"resubmitted" if resubmit else "submitted"}',
                         f'{note.customer.customer_name} — {note.grand_total:,.2f}')
    return note


def _post(note, entries, total, source, narration, employee, reverse):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from customer_management.utils.customer_ledger import customer_entity
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(note.company)
    ar = {'account': accounts.receivable(note.customer), 'subsidiary_entity': customer_entity(note.customer),
          'description': f'{narration} — {note.customer.customer_name}', ('credit' if reverse else 'debit'): total}
    return build_system_voucher(
        company=note.company, journal=accounts.journal(), date=note.document_date, source=source, document=note,
        lines=[ar] + entries, cost_center=accounts.cost_center(), narration=f'{narration} to '
        f'{note.customer.customer_name}', reference=note.customer_reference or note.note_no, employee=employee)


@transaction.atomic
def approve_credit_note(note, approver=None):
    from sales.common.document_voucher import line_entries
    from sales.receivables.utils import settlement_service
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    note = CreditNote.objects.select_for_update().get(pk=note.pk)
    if note.status != NoteStatus.PENDING_APPROVAL:
        raise ValidationError(f'Credit note {note.note_no} is not pending approval.')
    approver = approver or note.last_updated_by
    _check_credit_note(note)
    entries, total = line_entries(note, SalesAccounts(note.company), note.note_no, reverse=True)
    note.journal_entry = _post(note, entries, total, 'SALES_CREDIT_NOTE', f'Credit note {note.note_no}',
                               approver, reverse=True)
    note.status, note.approved_by, note.approved_at = NoteStatus.POSTED, approver, timezone.now()
    note.save(update_fields=['journal_entry', 'status', 'approved_by', 'approved_at', 'last_updated_at'])
    if note.invoice_id:
        item = settlement_service.find_item(note.customer, 'invoice', note.invoice_id)
        amount = min(note.unapplied_amount, item.open)
        if amount > ZERO:
            settlement_service.apply_credit_note(note.customer, item, note, amount, approver,
                                                 on_date=note.document_date)
    _intercompany('on_credit_note_posted', note)
    return note


class CreditNoteApprovalHandler:

    @staticmethod
    def post_approval_logic(task_object_id):
        note = CreditNote.objects.get(pk=task_object_id)
        approve_credit_note(note, final_approver(note))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        _reject(CreditNote, task_object_id)

    @staticmethod
    def get_main_status(task_object_id):
        return CreditNote.objects.get(pk=task_object_id).status.lower()


def _reject(model, pk):
    note = model.objects.select_for_update().get(pk=pk)
    if note.status != NoteStatus.PENDING_APPROVAL:
        raise ValidationError(f'{note.note_no} is not pending approval.')
    rejected_by, reason = rejection_of(note)
    note.status, note.rejection_reason = NoteStatus.REJECTED, reason
    note.last_updated_by = rejected_by or note.last_updated_by
    note.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])


@transaction.atomic
def reverse_credit_note(note, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    from sales.receivables.models import SettlementStatus
    from sales.receivables.utils import settlement_service
    note = CreditNote.objects.select_for_update().get(pk=note.pk)
    if note.status != NoteStatus.POSTED:
        raise ValidationError('Only a posted credit note can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    for settlement in note.settlements.filter(status=SettlementStatus.ACTIVE):
        settlement_service.unallocate(settlement, employee, f'Credit note {note.note_no} reversed')
    note.refresh_from_db()
    reverse_or_void_voucher(note.journal_entry, timezone.localdate(),
                            f'Reversal of credit note {note.note_no}: {reason}', employee=employee)
    note.status, note.reverse_reason, note.last_updated_by = NoteStatus.REVERSED, reason.strip(), employee
    note.save(update_fields=['status', 'reverse_reason', 'last_updated_by', 'last_updated_at'])
    _intercompany('on_credit_note_ended', note)
    return note


def _cancel(model, note, employee, reason):
    note = model.objects.select_for_update().get(pk=note.pk)
    if note.status not in NOTE_EDITABLE:
        raise ValidationError('Only a draft or rejected note can be cancelled; reverse a posted one.')
    note.status, note.cancel_reason, note.last_updated_by = NoteStatus.CANCELLED, reason or '', employee
    note.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return note


@transaction.atomic
def cancel_credit_note(note, employee, reason=''):
    note = _cancel(CreditNote, note, employee, reason)
    _intercompany('on_credit_note_ended', note)
    return note


def refresh_applied(note, applied):
    note.applied_amount = applied
    note.save(update_fields=['applied_amount', 'last_updated_at'])
    return note


# ── debit notes ─────────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def save_debit_note(note, data, employee, can_override_discount=False):
    if not (note._state.adding or note.is_editable):
        raise ValidationError(f'A {note.get_status_display().lower()} debit note cannot be changed.')
    invoice = data.pop('invoice', note.invoice if not note._state.adding else None)
    if invoice is not None and invoice.pk != note.invoice_id:
        _from_invoice_header(note, invoice)
        data.pop('customer', None)
    elif invoice is None:
        note.invoice = None
    if note.customer_id is None and data.get('customer') is None:
        raise ValidationError({'customer': 'Choose the customer.'})
    note.reason = data.pop('reason', note.reason)
    write_document(note, data, employee, can_override_discount)
    _check_invoice(note)
    return note


@transaction.atomic
def submit_debit_note(note, employee):
    from customer_management.utils.payment_terms import final_due_date
    note = DebitNote.objects.select_for_update().get(pk=note.pk)
    if note.status not in NOTE_EDITABLE:
        raise ValidationError(f'Debit note {note.note_no} is {note.get_status_display().lower()}.')
    if not note.lines.exists():
        raise ValidationError('Add at least one line.')
    _check_invoice(note)
    note.exchange_rate = _rate(note)
    note.due_date = final_due_date(note.payment_term, note.document_date)
    resubmit = note.status == NoteStatus.REJECTED
    note.status, note.rejection_reason, note.last_updated_by = NoteStatus.PENDING_APPROVAL, '', employee
    note.save(update_fields=['status', 'rejection_reason', 'exchange_rate', 'due_date', 'last_updated_by',
                             'last_updated_at'])
    submit_for_signatory(note, employee, f'Debit note {note.note_no} {"resubmitted" if resubmit else "submitted"}',
                         f'{note.customer.customer_name} — {note.grand_total:,.2f}')
    return note


@transaction.atomic
def approve_debit_note(note, approver=None):
    from sales.common.document_voucher import line_entries
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    note = DebitNote.objects.select_for_update().get(pk=note.pk)
    if note.status != NoteStatus.PENDING_APPROVAL:
        raise ValidationError(f'Debit note {note.note_no} is not pending approval.')
    approver = approver or note.last_updated_by
    entries, total = line_entries(note, SalesAccounts(note.company), note.note_no)
    note.journal_entry = _post(note, entries, total, 'SALES_DEBIT_NOTE', f'Debit note {note.note_no}', approver,
                               reverse=False)
    note.status, note.approved_by, note.approved_at = NoteStatus.POSTED, approver, timezone.now()
    note.save(update_fields=['journal_entry', 'status', 'approved_by', 'approved_at', 'last_updated_at'])
    return note


class DebitNoteApprovalHandler:

    @staticmethod
    def post_approval_logic(task_object_id):
        note = DebitNote.objects.get(pk=task_object_id)
        approve_debit_note(note, final_approver(note))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        _reject(DebitNote, task_object_id)

    @staticmethod
    def get_main_status(task_object_id):
        return DebitNote.objects.get(pk=task_object_id).status.lower()


@transaction.atomic
def reverse_debit_note(note, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    note = DebitNote.objects.select_for_update().get(pk=note.pk)
    if note.status != NoteStatus.POSTED:
        raise ValidationError('Only a posted debit note can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    if note.settled_amount > ZERO:
        raise ValidationError('Receipts, credit notes or write-offs are set against this debit note. '
                              'Unallocate them first.')
    reverse_or_void_voucher(note.journal_entry, timezone.localdate(),
                            f'Reversal of debit note {note.note_no}: {reason}', employee=employee)
    note.status, note.reverse_reason, note.last_updated_by = NoteStatus.REVERSED, reason.strip(), employee
    note.save(update_fields=['status', 'reverse_reason', 'last_updated_by', 'last_updated_at'])
    return note


@transaction.atomic
def cancel_debit_note(note, employee, reason=''):
    return _cancel(DebitNote, note, employee, reason)


def refresh_settled(note, settled):
    note.settled_amount = settled
    note.save(update_fields=['settled_amount', 'last_updated_at'])
    return note


def customer_notes(customer):
    rows = [{'id': str(n.pk), 'kind': 'credit_note', 'number': n.note_no, 'date': n.document_date,
             'total': n.grand_total, 'status': n.status} for n in CreditNote.objects.filter(customer=customer)
            .order_by('-document_date', '-created_at')[:10]]
    rows += [{'id': str(n.pk), 'kind': 'debit_note', 'number': n.note_no, 'date': n.document_date,
              'total': n.grand_total, 'status': n.status} for n in DebitNote.objects.filter(customer=customer)
             .order_by('-document_date', '-created_at')[:10]]
    return sorted(rows, key=lambda r: r['date'], reverse=True)[:10]
