"""
Collections (O-06): matching what a customer paid, or had deducted, against what they owe.

Open items     posted sales invoices, debit notes and IPCs carrying the customer's AR tag, oldest due first.
Credits        the customer's POSTED receipts (CUSTOMER / ADVANCE) with money not yet matched, and
               posted credit notes not yet set against anything.

Where a receipt's money sits, mirroring ``ReceiptPostingService``:
  CUSTOMER receipt with no allocations when posted → all of it was credited to AR
  CUSTOMER receipt allocated when posted           → the allocated part to AR, the rest to customer advance
  ADVANCE receipt                                  → all of it to customer advance
Matching against the AR part needs no voucher (unless the invoice sits in another AR account);
matching the advance part reclasses it: Dr customer advance / Cr AR. A receipt and an invoice at
different exchange rates realise the difference to FX gain / loss. Every settlement voucher goes
to Finance like any other system voucher (source AR_SETTLEMENT).

    open_items, receipt_credits, note_credits, allocate, apply_credit_note, apply_order_advances,
    auto_match, unallocate
    create_certificate, post_certificate, reverse_certificate
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from sales.receivables.models import (
    ARSettlement, CertificateStatus, CertificateType, SettlementSource, SettlementStatus, WithholdingCertificate,
)

ZERO = Decimal('0')
MILL = Decimal('0.001')
RECEIPT_TYPES = ('CUSTOMER', 'ADVANCE')
DEAD_RECEIPT = ('REVERSED', 'CANCELLED', 'REJECTED')
# Settlements that leave no ReceiptAllocation behind (receipt matches do, and are counted through it).
NON_RECEIPT_SOURCES = (SettlementSource.CERTIFICATE, SettlementSource.CREDIT_NOTE, SettlementSource.WRITE_OFF)


def _m(value):
    return Decimal(str(value or 0)).quantize(MILL, ROUND_HALF_UP)


# ── open items ──────────────────────────────────────────────────────────────────────────────────

@dataclass
class OpenItem:
    kind: str            # 'invoice' | 'debit_note' | 'ipc'
    obj: object
    number: str
    date: object
    due_date: object
    currency: object     # Currency (never None)
    rate: Decimal        # base per unit of currency at booking
    ar_account: object
    total: Decimal
    open: Decimal

    def as_dict(self):
        return {'kind': self.kind, 'id': str(self.obj.pk), 'number': self.number, 'date': self.date,
                'due_date': self.due_date, 'currency': self.currency.code, 'total': self.total, 'open': self.open,
                'overdue_days': max(0, (timezone.localdate() - self.due_date).days) if self.due_date else 0}


def _settled(obj, sources=None):
    qs = ARSettlement.objects.filter(target_content_type=ContentType.objects.get_for_model(obj),
                                     target_object_id=str(obj.pk), status=SettlementStatus.ACTIVE)
    if sources:
        qs = qs.filter(source__in=sources)
    return qs.aggregate(t=Sum('amount'))['t'] or ZERO


def _ar_line(entry, entity):
    if entry is None or entry.status in ('ARCHIVED', 'REVERSED', 'DRAFT') or entity is None:
        return None
    return entry.lines.filter(subsidiary_entity=entity, debit__gt=0).select_related('account').first()


def _invoice_item(invoice, entity, base):
    line = _ar_line(invoice.journal_entry, entity)
    return OpenItem('invoice', invoice, invoice.invoice_no, invoice.document_date, invoice.due_date,
                    invoice.currency or base, invoice.exchange_rate or Decimal('1'),
                    line.account if line else None, invoice.grand_total,
                    max(ZERO, invoice.grand_total - _settled(invoice)))


def _debit_note_item(note, entity, base):
    line = _ar_line(note.journal_entry, entity)
    return OpenItem('debit_note', note, note.note_no, note.document_date, note.due_date,
                    note.currency or base, note.exchange_rate or Decimal('1'),
                    line.account if line else None, note.grand_total,
                    max(ZERO, note.grand_total - _settled(note)))


def _ipc_item(ipc, entity, base):
    from accounting.receipt_management.models import ReceiptAllocation
    line = _ar_line(ipc.journal_entry, entity)
    if line is None:
        return None
    allocated = (ReceiptAllocation.objects.filter(
        target_content_type=ContentType.objects.get_for_model(ipc), target_object_id=str(ipc.pk))
        .exclude(receipt__status__in=DEAD_RECEIPT).aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    total = line.debit
    open_amount = max(ZERO, total - allocated - _settled(ipc, NON_RECEIPT_SOURCES))
    when = ipc.certified_at.date() if ipc.certified_at else ipc.period_to
    return OpenItem('ipc', ipc, f'{ipc.contract.contract_no} / IPC {ipc.ipc_no}', when, when, base, Decimal('1'),
                    line.account, total, open_amount)


def open_items(customer, include_settled=False):
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    from customer_management.utils.customer_ledger import customer_entity
    from project_management.planning_and_forecasting.models.construction_billing import InterimPaymentCertificate
    from sales.sales_invoice.models import InvoiceStatus, SalesInvoice
    from sales.sales_return.models import DebitNote, NoteStatus
    entity = customer_entity(customer, create=False)
    base = base_currency(customer.company)
    items = [_invoice_item(i, entity, base) for i in SalesInvoice.objects.filter(
        customer=customer, status=InvoiceStatus.POSTED).select_related('currency', 'journal_entry')]
    items += [_debit_note_item(n, entity, base) for n in DebitNote.objects.filter(
        customer=customer, status=NoteStatus.POSTED).select_related('currency', 'journal_entry')]
    if entity is not None:
        ipcs = InterimPaymentCertificate.objects.filter(
            company=customer.company, journal_entry__lines__subsidiary_entity=entity).distinct()
        items += [i for i in (_ipc_item(ipc, entity, base) for ipc in ipcs) if i is not None]
    if not include_settled:
        items = [i for i in items if i.open > ZERO]
    return sorted(items, key=lambda i: (i.due_date or i.date, i.date, i.number))


def find_item(customer, kind, pk):
    for item in open_items(customer, include_settled=True):
        if item.kind == kind and str(item.obj.pk) == str(pk):
            return item
    what = {'invoice': 'invoice', 'debit_note': 'debit note'}.get(kind, 'IPC')
    raise ValidationError(f'That {what} is not an open item of {customer.customer_name}.')


# ── receipt credits ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Credit:
    receipt: object
    free_ar: Decimal
    free_advance: Decimal
    held: Decimal

    @property
    def free(self):
        return self.free_ar + self.free_advance

    def as_dict(self):
        r = self.receipt
        return {'id': str(r.pk), 'receipt_no': r.receipt_no, 'receipt_type': r.receipt_type,
                'receipt_date': r.receipt_date, 'currency': r.currency.code, 'amount': r.amount,
                'free': self.free, 'held_for_orders': self.held}


def receipt_credit(receipt):
    from sales.sales_order.models import SalesOrderAdvance
    ours = ARSettlement.objects.filter(receipt=receipt, status=SettlementStatus.ACTIVE)
    pre = (receipt.allocations.filter(ar_settlement__isnull=True)
           .aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    if receipt.receipt_type == 'CUSTOMER':
        ar_part = min(pre, receipt.amount) if pre > ZERO else receipt.amount
    else:
        ar_part = ZERO
    advance_part = receipt.amount - ar_part
    used_ar = sum((s.amount - s.from_advance for s in ours), ZERO)
    used_advance = sum((s.from_advance for s in ours), ZERO)
    held = sum((a.amount - a.adjusted_amount for a in SalesOrderAdvance.objects.filter(receipt=receipt)), ZERO)
    # Allocations made before posting already used the AR part (all of it, when there were any).
    free_ar = max(ZERO, ar_part - min(pre, ar_part) - used_ar)
    free_advance = max(ZERO, advance_part - used_advance - held)
    return Credit(receipt, free_ar, free_advance, held)


def note_credits(customer):
    """Posted credit notes with value not yet set against an invoice or debit note, oldest first."""
    from sales.sales_return.models import CreditNote, NoteStatus
    notes = CreditNote.objects.filter(customer=customer, status=NoteStatus.POSTED).select_related('currency')
    return [n for n in notes.order_by('document_date', 'created_at') if n.unapplied_amount > ZERO]


def note_credit_dict(note, base):
    return {'id': str(note.pk), 'note_no': note.note_no, 'note_date': note.document_date,
            'currency': (note.currency or base).code, 'amount': note.grand_total, 'free': note.unapplied_amount}


def receipt_credits(customer):
    from accounting.receipt_management.models import Receipt
    from customer_management.utils.customer_ledger import customer_entity
    entity = customer_entity(customer, create=False)
    if entity is None:
        return []
    receipts = Receipt.objects.filter(company=customer.company, payer_subsidiary_entity=entity,
                                      receipt_type__in=RECEIPT_TYPES, status='POSTED').select_related('currency')
    credits = [receipt_credit(r) for r in receipts.order_by('receipt_date', 'created_at')]
    return [c for c in credits if c.free > ZERO]


# ── vouchers ────────────────────────────────────────────────────────────────────────────────────

def _treasury(company):
    from accounting.bank_management.models import TreasuryAccountingConfig
    config = TreasuryAccountingConfig.objects.filter(company=company).first()
    if config is None:
        raise ValidationError('Treasury accounting is not configured for this company.')
    return config


def _receipt_ar_account(receipt):
    from accounting.receipt_management.utils.receipt_posting_service import ReceiptPostingService
    return ReceiptPostingService()._ar_account(receipt, _treasury(receipt.company))


def _net(lines):
    """One line per (account, party): a receipt and an invoice in the same AR control cancel out."""
    grouped = {}
    for line in lines:
        key = (line['account'].pk, getattr(line.get('subsidiary_entity'), 'pk', None))
        amount = _m(line.get('debit')) - _m(line.get('credit'))
        if key in grouped:
            grouped[key]['debit'] += amount
        else:
            grouped[key] = {**line, 'debit': amount, 'credit': ZERO}
    return [l for l in grouped.values() if l['debit'] != ZERO]


def _post(company, document, lines, narration, employee, on_date, reference='', source='AR_SETTLEMENT'):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    lines = _net(lines)
    if not lines:
        return None
    accounts = SalesAccounts(company)
    return build_system_voucher(company=company, journal=accounts.journal(), date=on_date, source=source,
                                document=document, lines=lines, cost_center=accounts.cost_center(),
                                narration=narration, reference=reference,
                                employee=employee)


def _fx_line(company, difference, text):
    if difference == ZERO:
        return []
    treasury = _treasury(company)
    if difference > ZERO:
        account = treasury.fx_realized_gain
        line = {'account': account, 'credit': difference, 'description': f'FX gain {text}'}
    else:
        account = treasury.fx_realized_loss
        line = {'account': account, 'debit': -difference, 'description': f'FX loss {text}'}
    if account is None:
        raise ValidationError('Set the realised FX gain/loss accounts in Treasury Configuration.')
    return [line]


def _refresh(item):
    if item.kind == 'invoice':
        from sales.sales_invoice.utils.invoice_service import refresh_payment
        refresh_payment(item.obj, _settled(item.obj))
    elif item.kind == 'debit_note':
        from sales.sales_return.utils.note_service import refresh_settled
        refresh_settled(item.obj, _settled(item.obj))


def _refresh_note(note):
    from sales.sales_return.utils.note_service import refresh_applied
    applied = (ARSettlement.objects.filter(credit_note=note, status=SettlementStatus.ACTIVE)
               .aggregate(t=Sum('amount'))['t'] or ZERO)
    refresh_applied(note, applied)


# ── allocate / unallocate ───────────────────────────────────────────────────────────────────────

def _check_amount(item, amount):
    if amount <= ZERO:
        raise ValidationError('Enter an amount above zero.')
    if amount > item.open:
        raise ValidationError(f'{item.number} has only {item.open:,.2f} open.')
    if item.ar_account is None:
        raise ValidationError(f'{item.number} has no receivable on the ledger for this customer.')


@transaction.atomic
def allocate(customer, item, receipt, amount, employee, order_advance=None, on_date=None):
    """Set ``amount`` (open-item currency) of a posted receipt against an open item."""
    from accounting.receipt_management.models import Receipt, ReceiptAllocation
    from customer_management.utils.customer_ledger import customer_entity
    receipt = Receipt.objects.select_for_update().select_related('currency').get(pk=receipt.pk)
    amount = _m(amount)
    entity = customer_entity(customer)
    if receipt.status != 'POSTED':
        raise ValidationError(f'{receipt.receipt_no} is {receipt.get_status_display().lower()}; '
                              'only a posted receipt can be matched.')
    if receipt.receipt_type not in RECEIPT_TYPES or receipt.payer_subsidiary_entity_id != entity.pk:
        raise ValidationError(f'{receipt.receipt_no} was not received from {customer.customer_name}.')
    if receipt.currency_id != item.currency.pk:
        raise ValidationError(f'{receipt.receipt_no} is in {receipt.currency.code} but {item.number} is in '
                              f'{item.currency.code}.')
    _check_amount(item, amount)
    credit = receipt_credit(receipt)
    if order_advance is not None:
        left = order_advance.amount - order_advance.adjusted_amount
        if amount > left:
            raise ValidationError(f'Only {left:,.2f} of that order advance is left.')
        from_ar, from_advance = ZERO, amount
    else:
        if amount > credit.free:
            raise ValidationError(f'Only {credit.free:,.2f} of {receipt.receipt_no} is free to match.')
        from_ar = min(amount, credit.free_ar)
        from_advance = amount - from_ar

    allocation = ReceiptAllocation.objects.create(
        receipt=receipt, target_content_type=ContentType.objects.get_for_model(item.obj),
        target_object_id=str(item.obj.pk), reference=item.number[:255], allocated_amount=amount)
    settlement = ARSettlement.objects.create(
        company=customer.company, customer=customer,
        target_content_type=allocation.target_content_type, target_object_id=allocation.target_object_id,
        target_reference=item.number[:120],
        source=SettlementSource.ADVANCE if order_advance is not None else SettlementSource.RECEIPT,
        receipt=receipt, order_advance=order_advance, receipt_allocation=allocation,
        settlement_date=on_date or timezone.localdate(), amount=amount, from_advance=from_advance,
        created_by=employee)

    r_rate, i_rate = receipt.fx_rate or Decimal('1'), item.rate
    text = f'{receipt.receipt_no} → {item.number}'
    lines = []
    if from_ar:
        lines.append({'account': _receipt_ar_account(receipt), 'debit': _m(from_ar * r_rate),
                      'subsidiary_entity': entity, 'description': f'Receipt matched {text}'})
    if from_advance:
        advance = _treasury(customer.company).customer_advance_account
        if advance is None:
            raise ValidationError('Set the customer advance account in Treasury Configuration.')
        lines.append({'account': advance, 'debit': _m(from_advance * r_rate), 'subsidiary_entity': entity,
                      'description': f'Advance applied {text}'})
    lines.append({'account': item.ar_account, 'credit': _m(amount * i_rate), 'subsidiary_entity': entity,
                  'description': f'Settle {text}'})
    difference = _m(amount * r_rate) - _m(amount * i_rate)
    lines += _fx_line(customer.company, difference, text)
    settlement.fx_difference = difference
    settlement.journal_entry = _post(customer.company, settlement, lines, f'Receipt matched: {text}', employee,
                                     settlement.settlement_date, receipt.receipt_no)
    settlement.save(update_fields=['fx_difference', 'journal_entry'])
    if order_advance is not None:
        order_advance.adjusted_amount += amount
        order_advance.save(update_fields=['adjusted_amount'])
    _refresh(item)
    return settlement


def _note_ar_account(note, entity):
    line = note.journal_entry.lines.filter(subsidiary_entity=entity, credit__gt=0).select_related('account').first()
    if line is None:
        raise ValidationError(f'Credit note {note.note_no} has no receivable credit on the ledger.')
    return line.account


@transaction.atomic
def apply_credit_note(customer, item, note, amount, employee, on_date=None):
    """Set ``amount`` of a posted credit note against an open item (same currency)."""
    from customer_management.utils.customer_ledger import customer_entity
    from sales.sales_return.models import CreditNote, NoteStatus
    note = CreditNote.objects.select_for_update(of=('self',)).select_related('currency', 'journal_entry').get(pk=note.pk)
    amount = _m(amount)
    entity = customer_entity(customer)
    if note.status != NoteStatus.POSTED:
        raise ValidationError(f'Credit note {note.note_no} is not posted.')
    if note.customer_id != customer.pk:
        raise ValidationError(f'Credit note {note.note_no} is not {customer.customer_name}\'s.')
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    note_currency = note.currency or base_currency(customer.company)
    if note_currency.pk != item.currency.pk:
        raise ValidationError(f'{note.note_no} is in {note_currency.code} but {item.number} is in '
                              f'{item.currency.code}.')
    _check_amount(item, amount)
    if amount > note.unapplied_amount:
        raise ValidationError(f'Only {note.unapplied_amount:,.2f} of {note.note_no} is left to set off.')
    settlement = ARSettlement.objects.create(
        company=customer.company, customer=customer,
        target_content_type=ContentType.objects.get_for_model(item.obj), target_object_id=str(item.obj.pk),
        target_reference=item.number[:120], source=SettlementSource.CREDIT_NOTE, credit_note=note,
        settlement_date=on_date or timezone.localdate(), amount=amount, created_by=employee)
    n_rate, i_rate = note.exchange_rate or Decimal('1'), item.rate
    text = f'{note.note_no} → {item.number}'
    lines = [{'account': _note_ar_account(note, entity), 'debit': _m(amount * n_rate), 'subsidiary_entity': entity,
              'description': f'Credit note applied {text}'},
             {'account': item.ar_account, 'credit': _m(amount * i_rate), 'subsidiary_entity': entity,
              'description': f'Settle {text}'}]
    difference = _m(amount * n_rate) - _m(amount * i_rate)
    lines += _fx_line(customer.company, difference, text)
    settlement.fx_difference = difference
    settlement.journal_entry = _post(customer.company, settlement, lines, f'Credit note applied: {text}', employee,
                                     settlement.settlement_date, note.note_no)
    settlement.save(update_fields=['fx_difference', 'journal_entry'])
    _refresh(item)
    _refresh_note(note)
    return settlement


def apply_order_advances(invoice, employee):
    """On approval: the order's linked advances (posted receipts only) settle the new invoice, oldest first."""
    if not invoice.sales_order_id:
        return []
    item = find_item(invoice.customer, 'invoice', invoice.pk)
    applied = []
    for link in invoice.sales_order.advances.select_related('receipt').order_by('linked_at'):
        left = link.amount - link.adjusted_amount
        if item.open <= ZERO or left <= ZERO or link.receipt.status != 'POSTED':
            continue
        if link.receipt.currency_id != item.currency.pk:
            continue
        amount = min(left, item.open)
        applied.append(allocate(invoice.customer, item, link.receipt, amount, employee, order_advance=link,
                                on_date=invoice.document_date))
        item = find_item(invoice.customer, 'invoice', invoice.pk)
    return applied


@transaction.atomic
def unallocate(settlement, employee, reason=''):
    settlement = ARSettlement.objects.select_for_update().get(pk=settlement.pk)
    if settlement.status != SettlementStatus.ACTIVE:
        raise ValidationError('This settlement is already undone.')
    if settlement.source == SettlementSource.CERTIFICATE:
        raise ValidationError('Reverse the withholding certificate to undo its settlements.')
    if settlement.source == SettlementSource.WRITE_OFF:
        raise ValidationError('Reverse the write-off to undo it.')
    _undo(settlement, employee, reason or 'Unallocated')
    if settlement.receipt_allocation_id:
        settlement.receipt_allocation.delete()
    if settlement.order_advance_id:
        link = settlement.order_advance
        link.adjusted_amount = max(ZERO, link.adjusted_amount - settlement.amount)
        link.save(update_fields=['adjusted_amount'])
    _refresh_target(settlement)
    if settlement.credit_note_id:
        _refresh_note(settlement.credit_note)
    return settlement


def _undo(settlement, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    if settlement.journal_entry_id:
        reverse_or_void_voucher(settlement.journal_entry, timezone.localdate(),
                                f'{reason} ({settlement.target_reference})', employee=employee)
    settlement.status, settlement.reversed_by, settlement.reversed_at = (
        SettlementStatus.REVERSED, employee, timezone.now())
    settlement.save(update_fields=['status', 'reversed_by', 'reversed_at'])


def _refresh_target(settlement):
    from sales.sales_invoice.models import SalesInvoice
    from sales.sales_return.models import DebitNote
    model = settlement.target_content_type.model_class()
    if model is SalesInvoice:
        from sales.sales_invoice.utils.invoice_service import refresh_payment
        invoice = SalesInvoice.objects.get(pk=settlement.target_object_id)
        refresh_payment(invoice, _settled(invoice))
    elif model is DebitNote:
        from sales.sales_return.utils.note_service import refresh_settled
        note = DebitNote.objects.get(pk=settlement.target_object_id)
        refresh_settled(note, _settled(note))


# ── auto-match ──────────────────────────────────────────────────────────────────────────────────

def auto_match(customer, employee=None, apply=False):
    """Oldest open item first, against the oldest free credit in the same currency: credit notes
    first (they carry no money to bank), then receipts."""
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    base = base_currency(customer.company)
    sources = [('credit_note', n, n.note_no, (n.currency_id or base.pk), n.unapplied_amount)
               for n in note_credits(customer)]
    sources += [('receipt', c.receipt, c.receipt.receipt_no, c.receipt.currency_id, c.free)
                for c in receipt_credits(customer)]
    remaining = {obj.pk: free for _, obj, _, _, free in sources}
    plan = []
    for item in open_items(customer):
        need = item.open
        for kind, obj, number, currency_id, _ in sources:
            if need <= ZERO:
                break
            free = remaining[obj.pk]
            if free <= ZERO or currency_id != item.currency.pk or item.ar_account is None:
                continue
            amount = min(need, free)
            plan.append((item, kind, obj, number, amount))
            remaining[obj.pk] -= amount
            need -= amount
    rows = [{'item': item.as_dict(), 'source': kind, 'receipt': number, 'receipt_id': str(obj.pk),
             'amount': amount} for item, kind, obj, number, amount in plan]
    if apply:
        with transaction.atomic():
            for item, kind, obj, _, amount in plan:
                current = find_item(customer, item.kind, item.obj.pk)
                if kind == 'credit_note':
                    apply_credit_note(customer, current, obj, amount, employee)
                else:
                    allocate(customer, current, obj, amount, employee)
    return rows


# ── withholding certificates ────────────────────────────────────────────────────────────────────

def _cert_account(cert):
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(cert.company)
    if cert.tax_code_id:
        return accounts.tax(cert.tax_code)
    field = 'vds_receivable_account' if cert.certificate_type == CertificateType.VDS else 'ait_receivable_account'
    return accounts.for_field(field, 'VDS receivable' if cert.certificate_type == CertificateType.VDS
                              else 'AIT receivable')


def _check_tax_code(cert):
    wanted = 'VDS_RECEIVABLE' if cert.certificate_type == CertificateType.VDS else 'AIT_RECEIVABLE'
    if cert.tax_code_id and (cert.tax_code.tax_type != wanted or cert.tax_code.company_id != cert.company_id):
        raise ValidationError({'tax_code': f'Choose a {wanted.replace("_", " ").lower()} tax code of this company.'})


@transaction.atomic
def save_certificate(cert, data, employee):
    if not cert._state.adding and cert.status != CertificateStatus.DRAFT:
        raise ValidationError('Only a draft certificate can be changed.')
    for field in ('customer', 'certificate_type', 'tax_code', 'certificate_no', 'certificate_date', 'receipt',
                  'amount', 'allocations', 'notes'):
        if field in data:
            setattr(cert, field, data[field])
    if cert.customer.company_id != cert.company_id:
        raise ValidationError({'customer': 'The customer belongs to another company.'})
    if cert.amount is None or cert.amount <= ZERO:
        raise ValidationError({'amount': 'Enter the amount on the certificate.'})
    _check_tax_code(cert)
    cert.allocations = [{'kind': a.get('kind', 'invoice'), 'id': str(a['id']), 'amount': str(_m(a['amount']))}
                        for a in cert.allocations or []]
    if cert._state.adding:
        cert.created_by = employee
    cert.save()
    return cert


@transaction.atomic
def post_certificate(cert, employee):
    from customer_management.utils.customer_ledger import customer_entity
    cert = WithholdingCertificate.objects.select_for_update().get(pk=cert.pk)
    if cert.status != CertificateStatus.DRAFT:
        raise ValidationError('Only a draft certificate can be posted.')
    if not cert.allocations:
        raise ValidationError('Say which invoices the certificate settles.')
    total = sum((_m(a['amount']) for a in cert.allocations), ZERO)
    if total != _m(cert.amount):
        raise ValidationError(f'The allocations add up to {total:,.2f}, not the certificate\'s {cert.amount:,.2f}.')
    customer, entity = cert.customer, customer_entity(cert.customer)
    receivable = _cert_account(cert)
    lines = []
    for row in cert.allocations:
        item = find_item(customer, row.get('kind', 'invoice'), row['id'])
        amount = _m(row['amount'])
        _check_amount(item, amount)
        base = _m(amount * item.rate)
        text = f'{cert.get_certificate_type_display()} {cert.certificate_no} → {item.number}'
        lines.append({'account': receivable, 'debit': base, 'subsidiary_entity': entity, 'description': text})
        lines.append({'account': item.ar_account, 'credit': base, 'subsidiary_entity': entity, 'description': text})
        ARSettlement.objects.create(
            company=cert.company, customer=customer, target_content_type=ContentType.objects.get_for_model(item.obj),
            target_object_id=str(item.obj.pk), target_reference=item.number[:120],
            source=SettlementSource.CERTIFICATE, certificate=cert, settlement_date=cert.certificate_date,
            amount=amount, created_by=employee)
        _refresh(item)
    cert.journal_entry = _post(cert.company, cert, lines,
                               f'{cert.get_certificate_type_display()} certificate {cert.certificate_no} from '
                               f'{customer.customer_name}', employee, cert.certificate_date, cert.certificate_no)
    cert.settlements.update(journal_entry=cert.journal_entry)
    cert.status, cert.posted_by, cert.posted_at = CertificateStatus.POSTED, employee, timezone.now()
    cert.save(update_fields=['journal_entry', 'status', 'posted_by', 'posted_at', 'last_updated_at'])
    return cert


@transaction.atomic
def reverse_certificate(cert, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    cert = WithholdingCertificate.objects.select_for_update().get(pk=cert.pk)
    if cert.status != CertificateStatus.POSTED:
        raise ValidationError('Only a posted certificate can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    reverse_or_void_voucher(cert.journal_entry, timezone.localdate(),
                            f'Reversal of certificate {cert.certificate_no}: {reason}', employee=employee)
    for settlement in cert.settlements.filter(status=SettlementStatus.ACTIVE):
        settlement.status, settlement.reversed_by, settlement.reversed_at = (
            SettlementStatus.REVERSED, employee, timezone.now())
        settlement.save(update_fields=['status', 'reversed_by', 'reversed_at'])
        _refresh_target(settlement)
    cert.status, cert.reverse_reason = CertificateStatus.REVERSED, reason.strip()
    cert.save(update_fields=['status', 'reverse_reason', 'last_updated_at'])
    return cert


@transaction.atomic
def cancel_certificate(cert, employee):
    if cert.status != CertificateStatus.DRAFT:
        raise ValidationError('Only a draft certificate can be cancelled.')
    cert.status = CertificateStatus.CANCELLED
    cert.save(update_fields=['status', 'last_updated_at'])
    return cert


# ── open amount for the receipt page (F-4) ─────────────────────────────────────────────────────

def _other_receipt_allocations(obj, receipt, legacy_only):
    from accounting.receipt_management.models import ReceiptAllocation
    qs = (ReceiptAllocation.objects.filter(target_content_type=ContentType.objects.get_for_model(obj),
                                           target_object_id=str(obj.pk))
          .exclude(receipt__status__in=DEAD_RECEIPT).exclude(receipt=receipt))
    if legacy_only:
        qs = qs.filter(ar_settlement__isnull=True)
    return qs.aggregate(t=Sum('allocated_amount'))['t'] or ZERO


def document_open_for_receipt(obj, receipt):
    """A sales invoice or debit note: posted value less settlements and other receipts' allocations."""
    if obj.status != 'POSTED':
        return ZERO
    return max(ZERO, obj.grand_total - _settled(obj) - _other_receipt_allocations(obj, receipt, True))


def ipc_open_for_receipt(ipc, receipt):
    entry = ipc.journal_entry
    if entry is None or entry.status in ('ARCHIVED', 'REVERSED', 'DRAFT'):
        return None
    line = entry.lines.filter(debit__gt=0, subsidiary_entity_type='CUSTOMER').first()
    if line is None:
        return None     # an untagged legacy IPC: nothing to measure against
    return max(ZERO, line.debit - _other_receipt_allocations(ipc, receipt, False)
               - _settled(ipc, NON_RECEIPT_SOURCES))


# ── reads ───────────────────────────────────────────────────────────────────────────────────────

def settlements_for(obj):
    qs = ARSettlement.objects.filter(target_content_type=ContentType.objects.get_for_model(obj),
                                     target_object_id=str(obj.pk)).select_related(
        'receipt', 'certificate', 'credit_note', 'write_off', 'journal_entry')
    return [{'id': str(s.pk), 'date': s.settlement_date, 'source': s.source, 'source_display': s.get_source_display(),
             'reference': (s.receipt.receipt_no if s.receipt_id else
                           s.certificate.certificate_no if s.certificate_id else
                           s.credit_note.note_no if s.credit_note_id else
                           s.write_off.document_no if s.write_off_id else ''),
             'amount': s.amount, 'from_advance': s.from_advance, 'fx_difference': s.fx_difference,
             'voucher_no': getattr(s.journal_entry, 'doc_no', None), 'status': s.status}
            for s in qs.order_by('settlement_date', 'created_at')]


def customer_open_items(customer):
    return [i.as_dict() for i in open_items(customer)[:10]]


def receipt_has_settlements(receipt):
    return ARSettlement.objects.filter(receipt=receipt, status=SettlementStatus.ACTIVE).exists()
