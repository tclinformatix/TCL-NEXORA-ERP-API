"""
AR ageing, customer statement and dunning (O-10, O-11).

Ageing is built on the open items Collections already works from (``settlement_service.open_items``:
posted invoices, debit notes and customer-tagged IPCs), so the two can never disagree. Today's
figures are Collections' figures exactly; for an earlier ``as_of`` an item counts when it was dated
by then, and only settlements dated by then (and not undone by then) reduce it.

The statement is read off the general ledger instead: every voucher line tagged with the customer
on a receivable or advance account, one row per voucher. That puts reversals on the date they
happened and FX differences where they arose, and its closing balance is the customer's sub-ledger
balance. Withholding receivables (VDS/AIT) carry the customer's tag too but are owed by the tax
authority, so they are left out (``customer_ledger.withholding_accounts``).

    ar_open_items(company, customer=None, as_of=None) -> [AgedItem]
    unapplied_credits(company, customer=None, as_of=None) -> [dict]
    ageing(company, as_of=None, customer=None) -> {buckets, customers, totals}
    statement(customer, date_from, date_to) -> {opening, rows, closing, ageing}
    dunning_list(company, as_of=None) · log_reminder(customer, level, employee, ...) · dunning_dict(log)
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.utils import timezone

from sales.receivables.models import ARSettlement, DunningLevel, DunningLog, SettlementStatus

ZERO = Decimal('0')
MILL = Decimal('0.001')
# key, label, first overdue day, last overdue day (None: open-ended)
BUCKETS = (
    ('current', 'Current', None, 0),
    ('d1_30', '1–30 days', 1, 30),
    ('d31_60', '31–60 days', 31, 60),
    ('d61_90', '61–90 days', 61, 90),
    ('d91_180', '91–180 days', 91, 180),
    ('over_180', 'Over 180 days', 181, None),
)
SOURCE_LABELS = {
    'SALES_INVOICE': 'Invoice', 'SALES_DEBIT_NOTE': 'Debit note', 'SALES_CREDIT_NOTE': 'Credit note',
    'AR_WRITE_OFF': 'Write-off', 'AR_SETTLEMENT': 'Settlement', 'IPC': 'IPC', 'RA_BILL': 'RA bill',
    'REVENUE_RECOGNITION': 'Revenue recognition', 'RECEIPT': 'Receipt', 'CUSTOMER_RECEIPT': 'Receipt',
}
# The document behind a voucher names it better than its source where the source is generic or blank.
DOCUMENT_LABELS = {'receipt': 'Receipt', 'withholdingcertificate': 'VDS / AIT certificate'}


def _m(value):
    return Decimal(str(value or 0)).quantize(MILL, ROUND_HALF_UP)


def bucket_of(days):
    for key, _, start, end in BUCKETS:
        if (start is None or days >= start) and (end is None or days <= end):
            return key
    return BUCKETS[-1][0]


def _today_or(as_of):
    today = timezone.localdate()
    return today if as_of is None or as_of >= today else as_of


# ── open items ──────────────────────────────────────────────────────────────────────────────────

@dataclass
class AgedItem:
    customer: object
    kind: str
    obj: object
    number: str
    date: object
    due_date: object
    currency: str
    rate: Decimal
    total: Decimal
    open: Decimal
    as_of: object

    @property
    def open_base(self):
        return _m(self.open * self.rate)

    @property
    def overdue_days(self):
        due = self.due_date or self.date
        return max(0, (self.as_of - due).days) if due else 0

    @property
    def bucket(self):
        return bucket_of(self.overdue_days)

    def as_dict(self):
        return {'customer_id': str(self.customer.pk), 'customer_name': self.customer.customer_name,
                'kind': self.kind, 'id': str(self.obj.pk), 'number': self.number, 'date': self.date,
                'due_date': self.due_date, 'currency': self.currency, 'total': self.total, 'open': self.open,
                'open_base': self.open_base, 'overdue_days': self.overdue_days, 'bucket': self.bucket}


def _alive_at(qs, as_of, date_field):
    return qs.filter(**{f'{date_field}__lte': as_of}).filter(
        Q(status=SettlementStatus.ACTIVE) | Q(reversed_at__date__gt=as_of))


def _settled_as_of(obj, as_of, sources=None):
    qs = ARSettlement.objects.filter(target_content_type=ContentType.objects.get_for_model(obj),
                                     target_object_id=str(obj.pk))
    if sources:
        qs = qs.filter(source__in=sources)
    return _alive_at(qs, as_of, 'settlement_date').aggregate(t=Sum('amount'))['t'] or ZERO


def _ipc_paid_as_of(ipc, as_of):
    from accounting.receipt_management.models import ReceiptAllocation
    from sales.receivables.utils.settlement_service import DEAD_RECEIPT, NON_RECEIPT_SOURCES
    paid = (ReceiptAllocation.objects.filter(
        target_content_type=ContentType.objects.get_for_model(ipc), target_object_id=str(ipc.pk),
        receipt__receipt_date__lte=as_of).exclude(receipt__status__in=DEAD_RECEIPT)
        .aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    return paid + _settled_as_of(ipc, as_of, NON_RECEIPT_SOURCES)


def _customers(company, customer=None):
    from customer_management.models import Customer
    from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
    if customer is not None:
        return [customer]
    ids = SubsidiaryEntity.objects.filter(
        company=company, entity_type=SubsidiaryEntityType.CUSTOMER,
        content_type=ContentType.objects.get_for_model(Customer)).values_list('object_id', flat=True)
    return list(Customer.objects.filter(company=company, pk__in=list(ids)).order_by('customer_name'))


def ar_open_items(company, customer=None, as_of=None):
    """Every customer's open items at ``as_of`` (default today), oldest due first."""
    from sales.receivables.utils.settlement_service import open_items
    on = _today_or(as_of)
    past = on < timezone.localdate()
    found = []
    for party in _customers(company, customer):
        for item in open_items(party, include_settled=past):
            if item.date and item.date > on:
                continue
            if past:
                paid = _ipc_paid_as_of(item.obj, on) if item.kind == 'ipc' else _settled_as_of(item.obj, on)
                left = max(ZERO, item.total - paid)
            else:
                left = item.open
            if left > ZERO:
                found.append(AgedItem(party, item.kind, item.obj, item.number, item.date, item.due_date,
                                      item.currency.code, item.rate, item.total, left, on))
    return sorted(found, key=lambda i: (i.customer.customer_name, i.due_date or i.date, i.number))


# ── unapplied credits ───────────────────────────────────────────────────────────────────────────

def _receipt_free_as_of(receipt, as_of):
    used = (_alive_at(ARSettlement.objects.filter(receipt=receipt), as_of, 'settlement_date')
            .aggregate(t=Sum('amount'))['t'] or ZERO)
    legacy = (receipt.allocations.filter(ar_settlement__isnull=True)
              .aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    return max(ZERO, receipt.amount - used - legacy)


def _note_free_as_of(note, as_of):
    used = (_alive_at(ARSettlement.objects.filter(credit_note=note), as_of, 'settlement_date')
            .aggregate(t=Sum('amount'))['t'] or ZERO)
    return max(ZERO, note.grand_total - used)


def unapplied_credits(company, customer=None, as_of=None):
    """Receipt money and credit notes the customer has with us but not yet set against anything."""
    from accounting.journal.util_funcs.system_voucher_builder import base_currency
    from accounting.receipt_management.models import Receipt
    from customer_management.utils.customer_ledger import customer_entity
    from sales.receivables.utils.settlement_service import RECEIPT_TYPES, note_credits, receipt_credits
    from sales.sales_return.models import CreditNote, NoteStatus
    on = _today_or(as_of)
    past = on < timezone.localdate()
    rows = []
    for party in _customers(company, customer):
        if past:
            entity = customer_entity(party, create=False)
            receipts = [] if entity is None else Receipt.objects.filter(
                company=company, payer_subsidiary_entity=entity, receipt_type__in=RECEIPT_TYPES, status='POSTED',
                receipt_date__lte=on).select_related('currency')
            pairs = [(r, _receipt_free_as_of(r, on)) for r in receipts]
            notes = CreditNote.objects.filter(customer=party, status=NoteStatus.POSTED,
                                              document_date__lte=on).select_related('currency')
            note_pairs = [(n, _note_free_as_of(n, on)) for n in notes]
        else:
            pairs = [(c.receipt, c.free + c.held) for c in receipt_credits(party)]
            note_pairs = [(n, n.unapplied_amount) for n in note_credits(party)]
        rows += [{'customer_id': str(party.pk), 'customer_name': party.customer_name, 'kind': 'receipt',
                  'id': str(r.pk), 'number': r.receipt_no, 'date': r.receipt_date, 'currency': r.currency.code,
                  'free': free, 'free_base': _m(free * (r.fx_rate or 1))} for r, free in pairs if free > ZERO]
        rows += [{'customer_id': str(party.pk), 'customer_name': party.customer_name, 'kind': 'credit_note',
                  'id': str(n.pk), 'number': n.note_no, 'date': n.document_date,
                  'currency': (n.currency or base_currency(company)).code, 'free': free,
                  'free_base': _m(free * (n.exchange_rate or 1))} for n, free in note_pairs if free > ZERO]
    return rows


# ── ageing ──────────────────────────────────────────────────────────────────────────────────────

def _empty_buckets():
    return {key: ZERO for key, *_ in BUCKETS}


def ageing(company, as_of=None, customer=None):
    """Open amount (base currency) per customer and overdue bucket, credits shown beside it."""
    on = _today_or(as_of)
    items = ar_open_items(company, customer, on)
    credits = unapplied_credits(company, customer, on)
    rows = {}

    def row_for(customer_id, name):
        return rows.setdefault(customer_id, {
            'customer_id': customer_id, 'customer_name': name, 'buckets': _empty_buckets(), 'total_open': ZERO,
            'overdue': ZERO, 'credits': ZERO, 'net': ZERO, 'oldest_overdue_days': 0, 'items': 0})

    for item in items:
        row = row_for(str(item.customer.pk), item.customer.customer_name)
        row['buckets'][item.bucket] += item.open_base
        row['total_open'] += item.open_base
        row['items'] += 1
        if item.overdue_days > 0:
            row['overdue'] += item.open_base
            row['oldest_overdue_days'] = max(row['oldest_overdue_days'], item.overdue_days)
    for credit in credits:
        row_for(credit['customer_id'], credit['customer_name'])['credits'] += credit['free_base']
    totals = {'buckets': _empty_buckets(), 'total_open': ZERO, 'overdue': ZERO, 'credits': ZERO, 'net': ZERO}
    for row in rows.values():
        row['net'] = row['total_open'] - row['credits']
        for key in row['buckets']:
            totals['buckets'][key] += row['buckets'][key]
        for key in ('total_open', 'overdue', 'credits', 'net'):
            totals[key] += row[key]
    return {
        'as_of': on,
        'buckets': [{'key': key, 'label': label} for key, label, *_ in BUCKETS],
        'customers': sorted(rows.values(), key=lambda r: (-r['overdue'], -r['total_open'], r['customer_name'])),
        'totals': totals,
        'items': [i.as_dict() for i in items] if customer is not None else [],
        'credits': credits if customer is not None else [],
    }


def customer_ageing(customer):
    """Customer 360 section."""
    data = ageing(customer.company, customer=customer)
    row = data['customers'][0] if data['customers'] else None
    return {'buckets': data['buckets'], 'row': row}


# ── statement ───────────────────────────────────────────────────────────────────────────────────

def statement(customer, date_from, date_to):
    from customer_management.utils.customer_ledger import ledger_lines
    if date_from > date_to:
        raise ValidationError('The start date is after the end date.')
    lines = ledger_lines(customer)
    before = lines.filter(entry__date__lt=date_from).aggregate(d=Sum('debit'), c=Sum('credit'))
    opening = _m((before['d'] or ZERO) - (before['c'] or ZERO))
    grouped = (lines.filter(entry__date__gte=date_from, entry__date__lte=date_to)
               .values('entry_id', 'entry__date', 'entry__doc_no', 'entry__system_source', 'entry__reference',
                       'entry__narration', 'entry__status', 'entry__created_at',
                       'entry__external_model_content_type__model')
               .annotate(d=Sum('debit'), c=Sum('credit'))
               .order_by('entry__date', 'entry__created_at'))
    balance, rows = opening, []
    debits = credits = ZERO
    for g in grouped:
        net = _m((g['d'] or ZERO) - (g['c'] or ZERO))
        if net == ZERO:
            continue            # a reclass between the customer's own accounts (advance → AR)
        balance += net
        debit, credit = (net, ZERO) if net > ZERO else (ZERO, -net)
        debits += debit
        credits += credit
        source = g['entry__system_source'] or ''
        rows.append({'entry_id': str(g['entry_id']), 'date': g['entry__date'], 'voucher_no': g['entry__doc_no'],
                     'type': DOCUMENT_LABELS.get(g['entry__external_model_content_type__model'])
                     or SOURCE_LABELS.get(source, source.replace('_', ' ').title() or 'Journal'),
                     'source': source, 'reference': g['entry__reference'] or '',
                     'narration': g['entry__narration'] or '', 'status': g['entry__status'],
                     'debit': debit, 'credit': credit, 'balance': balance})
    aged = ageing(customer.company, date_to, customer)
    return {
        'customer': _customer_header(customer), 'company': _company_header(customer.company),
        'date_from': date_from, 'date_to': date_to, 'opening': opening, 'debits': debits, 'credits': credits,
        'closing': balance, 'rows': rows,
        'ageing': {'buckets': aged['buckets'],
                   'row': aged['customers'][0] if aged['customers'] else None,
                   'items': aged['items'], 'credits': aged['credits']},
    }


def _customer_header(customer):
    from customer_management.models import AddressType
    address = (customer.addresses.filter(address_type=AddressType.BILLING).order_by('-is_default').first()
               or customer.addresses.order_by('-is_default').first())
    return {'id': str(customer.pk), 'name': customer.customer_name, 'code': customer.customer_code,
            'address': address.address_line if address else '', 'bin_no': customer.bin_no,
            'email': customer.email, 'phone': customer.contact_no}


def _company_header(company):
    from sales.common.reports.document_pdf import company_letterhead
    head = company_letterhead(company)
    return {'name': head['name'], 'address': head['address']}


# ── dunning ─────────────────────────────────────────────────────────────────────────────────────

#: Opening paragraph of the printed reminder, per level (the PDF and the letter JSON share it).
LETTER_OPENINGS = {
    1: ('Our records show that the following amounts are past their due date. If you have already paid, please '
        'accept our thanks and ignore this letter; otherwise we would be grateful for your payment at your '
        'earliest convenience.'),
    2: ('Despite our earlier reminder, the following amounts remain unpaid past their due date. Please arrange '
        'payment within seven days, or contact us if there is a query on any item.'),
    3: ('This is our final notice. The following amounts remain unpaid despite earlier reminders. Unless payment '
        'is received within seven days, we will place your account on hold and may take further steps to '
        'recover the debt.'),
}

def level_for(days):
    return DunningLevel.FINAL if days > 60 else DunningLevel.FIRM if days > 30 else DunningLevel.FRIENDLY


def dunning_list(company, as_of=None):
    """Customers with overdue items, their last reminder and the level a next one should be."""
    on = _today_or(as_of)
    data = ageing(company, on)
    last = {}
    for log in DunningLog.objects.filter(company=company).order_by('customer_id', '-reminder_date', '-created_at'):
        last.setdefault(str(log.customer_id), log)
    rows = []
    for row in data['customers']:
        if row['overdue'] <= ZERO:
            continue
        previous = last.get(row['customer_id'])
        suggested = level_for(row['oldest_overdue_days'])
        if previous is not None:
            suggested = max(suggested, min(DunningLevel.FINAL, previous.level + 1))
        rows.append({**row, 'last_reminder': dunning_dict(previous, brief=True) if previous else None,
                     'suggested_level': int(suggested)})
    return {'as_of': on, 'buckets': data['buckets'], 'customers': rows}


def log_reminder(customer, level, employee, reminder_date=None, note=''):
    on = reminder_date or timezone.localdate()
    if int(level) not in DunningLevel.values:
        raise ValidationError({'level': 'Choose reminder level 1, 2 or 3.'})
    items = [i for i in ar_open_items(customer.company, customer, on) if i.overdue_days > 0]
    if not items:
        raise ValidationError(f'{customer.customer_name} has nothing overdue on {on}.')
    return DunningLog.objects.create(
        company=customer.company, customer=customer, level=int(level), reminder_date=on,
        overdue_amount=sum((i.open_base for i in items), ZERO),
        items=[{k: str(v) if isinstance(v, Decimal) else (v.isoformat() if hasattr(v, 'isoformat') else v)
                for k, v in i.as_dict().items()} for i in items],
        note=note or '', created_by=employee)


def dunning_dict(log, brief=False):
    data = {'id': str(log.pk), 'customer_id': str(log.customer_id), 'customer_name': log.customer.customer_name,
            'level': log.level, 'level_display': log.get_level_display(), 'reminder_date': log.reminder_date,
            'overdue_amount': log.overdue_amount,
            'created_by': getattr(log.created_by, 'employee_full_name', None)}
    if not brief:
        data.update({'note': log.note, 'items': log.items, 'opening': LETTER_OPENINGS.get(log.level, ''),
                     'customer': _customer_header(log.customer),
                     'company': _company_header(log.company)})
    return data
