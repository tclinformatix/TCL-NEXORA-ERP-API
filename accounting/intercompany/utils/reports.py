"""
Inter-company balances (I-03) and eliminations (I-04), one relation at a time.

reconcile(relation, as_of)
    The seller's due-from against the buyer's due-to, document by document. Each IC invoice is set
    beside the vendor bill it was mirrored into; every difference is given a reason (goods in
    transit, bill not booked, cash in transit, amounts differ, a buyer return the seller has not
    credited yet). Returns are listed debit note by credit note. The ledger balances of the two
    accounts are shown beside the document totals, posted and including vouchers still awaiting
    posting, so a voucher stuck in the queue is visible rather than silently missing.

eliminate(relation, date_from, date_to)
    What a consolidator removes for the period: IC revenue against the buyer's purchase cost, the
    due-to / due-from balances against each other, and an *estimate* of the seller's margin still
    sitting in the buyer's stock (unrealised profit). Read-only: Nexora has no consolidation
    ledger, so the entries are proposed, never posted.

All amounts are in base currency; a relation requires both companies to share it.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q, Sum
from django.utils import timezone

ZERO = Decimal('0')
CENT = Decimal('0.01')

POSTED_ENTRY = ('POSTED',)
LIVE_ENTRY = ('POSTED', 'SUBMITTED', 'RESUBMITTED')


def _m(value):
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


# ── shared lookups ──────────────────────────────────────────────────────────────────────────────

def _return_links(relation):
    from accounting.intercompany.models import IntercompanyReturnLink
    return (IntercompanyReturnLink.objects.filter(order_link__relation=relation, debit_note__status='POSTED')
            .select_related('debit_note__journal_entry', 'sales_return', 'credit_note'))


def _debit_note_date(debit_note):
    entry = debit_note.journal_entry
    return entry.date if entry is not None else timezone.localtime(debit_note.created_at).date()


def _buyer_credits(debit_note, key='amount_base'):
    """vendor bill id → what the buyer's debit note took off that bill (base currency)."""
    out = defaultdict(lambda: ZERO)
    for line in debit_note.line_items.all():
        for credit in line.bill_credits or []:
            out[str(credit['vendor_bill'])] += Decimal(str(credit.get(key) or 0))
    return out


def _note_posted(note, as_of):
    return note is not None and note.status == 'POSTED' and note.document_date <= as_of


def _invoice_links(relation):
    from accounting.intercompany.models import IntercompanyInvoiceLink
    return (IntercompanyInvoiceLink.objects.filter(order_link__relation=relation)
            .select_related('invoice', 'vendor_bill', 'order_link__sales_order'))


def ledger_balance(account, as_of, statuses=POSTED_ENTRY):
    """Debit-minus-credit of ``account`` up to ``as_of`` over entries in ``statuses``."""
    from accounting.models import JournalLine
    totals = JournalLine.objects.filter(account=account, entry__date__lte=as_of, entry__status__in=statuses) \
        .aggregate(d=Sum('debit'), c=Sum('credit'))
    return _m((totals['d'] or ZERO) - (totals['c'] or ZERO))


def bill_open_as_of(bill, as_of):
    """What the buyer still owes on ``bill`` at ``as_of``: posted payments dated by then reduce it."""
    from accounting.payment_management.models import PaymentAllocation
    paid = (PaymentAllocation.objects.filter(vendor_bill=bill, payment__status='POSTED',
                                             payment__payment_date__lte=as_of)
            .aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    rate = bill.exchange_rate or Decimal('1')
    other = (bill.advance_adjusted_amount or ZERO) + (bill.credited_amount or ZERO)
    return _m(max(ZERO, (bill.total_payable or ZERO) - paid - other) * rate)


def bill_excess_as_of(bill, as_of):
    """What ``bill`` was paid and credited beyond its total: a supplier credit the buyer holds."""
    from accounting.payment_management.models import PaymentAllocation
    paid = (PaymentAllocation.objects.filter(vendor_bill=bill, payment__status='POSTED',
                                             payment__payment_date__lte=as_of)
            .aggregate(t=Sum('allocated_amount'))['t'] or ZERO)
    rate = bill.exchange_rate or Decimal('1')
    other = (bill.advance_adjusted_amount or ZERO) + (bill.credited_amount or ZERO)
    return _m(max(ZERO, paid + other - (bill.total_payable or ZERO)) * rate)


# ── I-03 reconciliation ─────────────────────────────────────────────────────────────────────────

GOODS_IN_TRANSIT = 'Goods in transit: the buyer has not approved the receipt yet'
BILL_NOT_BOOKED = 'Bill not booked: the buyer bill is {status}'
CASH_IN_TRANSIT = 'Cash in transit: the buyer paid, the seller has not matched it yet'
SELLER_AHEAD = 'Seller matched a receipt the buyer has not paid on this bill'
AMOUNT_DIFFERS = 'Amounts differ: invoice {invoice} against bill {bill}'
NEEDS_ATTENTION = 'Needs attention: {message}'
UNMATCHED_RECEIPT = 'Receipt from the buyer not matched to an invoice yet'
CREDIT_IN_TRANSIT = 'Credit in transit: buyer debit note {debit_note} posted, seller {what}'
UNAPPLIED_CREDIT = 'Credit note on an invoice already settled: the buyer holds the same as a supplier credit'
SUPPLIER_CREDIT = 'Supplier credit: the bill was paid and credited beyond what it owed'


@dataclass
class Reconciliation:
    relation: object
    as_of: date
    rows: list = field(default_factory=list)
    receipts: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    credits: list = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)


def reconcile(relation, as_of=None):
    from accounting.intercompany.models import LinkStatus
    from sales.receivables.utils.ar_open_items import ar_open_items, unapplied_credits

    as_of = as_of or timezone.localdate()
    seller, buyer = relation.company, relation.buyer_company
    customer = relation.seller_customer
    open_by_invoice = {str(item.obj.pk): _m(item.open_base) for item in ar_open_items(seller, customer, as_of)
                       if item.kind == 'invoice'}

    result = Reconciliation(relation, as_of)
    explained = defaultdict(lambda: ZERO)

    # Buyer returns: the buyer's bill drops when its debit note posts, the seller's invoice only when
    # the credit note does. Pending = posted on the buyer side, not yet on the seller side.
    pending_by_bill = defaultdict(lambda: ZERO)
    pending_reason = {}
    other_excess = ZERO
    for r_link in _return_links(relation).order_by('created_at'):
        dn = r_link.debit_note
        if _debit_note_date(dn) > as_of:
            continue
        buyer_credit = _m(sum(_buyer_credits(dn).values(), ZERO))
        note = r_link.credit_note
        seller_credit = _m(note.grand_total * (note.exchange_rate or 1)) if _note_posted(note, as_of) else ZERO
        if r_link.status == LinkStatus.EXCEPTION:
            reason = NEEDS_ATTENTION.format(message=r_link.message or 'see the link')
        elif seller_credit:
            reason = ''
        elif note is not None:
            reason = CREDIT_IN_TRANSIT.format(debit_note=dn.debit_note_no,
                                              what=f'credit note {note.note_no} is {note.get_status_display().lower()}')
        elif r_link.sales_return_id:
            reason = CREDIT_IN_TRANSIT.format(debit_note=dn.debit_note_no,
                                              what=f'has not received return {r_link.return_no} yet')
        else:
            reason = CREDIT_IN_TRANSIT.format(debit_note=dn.debit_note_no, what='has no credit note')
        if not seller_credit:
            for bill_id, amount in _buyer_credits(dn).items():
                pending_by_bill[bill_id] += amount
                pending_reason.setdefault(bill_id, reason)
        result.returns.append({
            'debit_note_no': dn.debit_note_no, 'debit_note_date': _debit_note_date(dn),
            'reason_type': dn.get_reason_type_display(), 'buyer_credit': buyer_credit,
            'return_no': r_link.return_no,
            'return_status': r_link.sales_return.get_status_display() if r_link.sales_return_id else '',
            'note_no': r_link.note_no, 'note_status': note.get_status_display() if note else '',
            'seller_credit': seller_credit, 'difference': buyer_credit - seller_credit, 'reason': reason,
            'link_status': r_link.status})

    for link in _invoice_links(relation).filter(invoice__status='POSTED', invoice__document_date__lte=as_of) \
            .order_by('invoice__document_date', 'invoice__invoice_no'):
        invoice, bill = link.invoice, link.vendor_bill
        invoice_total = _m(invoice.grand_total * (invoice.exchange_rate or 1))
        seller_open = open_by_invoice.get(str(invoice.pk), ZERO)
        bill_booked = bill is not None and bill.status == 'POSTED'
        bill_total = _m((bill.total_payable or ZERO) * (bill.exchange_rate or 1)) if bill else ZERO
        buyer_open = bill_open_as_of(bill, as_of) if bill_booked else ZERO
        difference = seller_open - buyer_open

        # A buyer credit the seller has not matched yet lowers Buyer Open, unless the bill was already
        # settled: then it sits in the buyer's supplier credit (listed under credits) instead.
        key = str(bill.pk) if bill_booked else None
        pending = _m(pending_by_bill.pop(key, ZERO)) if key else ZERO
        excess = bill_excess_as_of(bill, as_of) if bill_booked else ZERO
        if excess:
            result.credits.append({'side': 'buyer', 'company': buyer.company_name, 'number': bill.bill_no,
                                   'date': bill.supplier_invoice_date, 'amount': excess, 'reason': SUPPLIER_CREDIT})
        if pending:
            explained[pending_reason[key].split(':')[0]] += pending
        in_excess = min(pending, excess)
        credit_part = pending - in_excess
        difference_left = difference - credit_part

        reason = ''
        if link.status == LinkStatus.EXCEPTION:
            reason = NEEDS_ATTENTION.format(message=link.message or 'see the link')
        elif bill is None:
            reason = GOODS_IN_TRANSIT
        elif not bill_booked:
            reason = BILL_NOT_BOOKED.format(status=bill.get_status_display().lower())
        elif bill_total != invoice_total:
            reason = AMOUNT_DIFFERS.format(invoice=f'{invoice_total:,.2f}', bill=f'{bill_total:,.2f}')
        elif difference_left > ZERO:
            reason = CASH_IN_TRANSIT
        elif difference_left < ZERO:
            reason = SELLER_AHEAD
        elif credit_part:
            reason = pending_reason[key]
        if difference_left:
            explained[reason.split(':')[0]] += difference_left
        other_excess += excess - in_excess

        result.rows.append({
            'invoice_id': str(invoice.pk), 'invoice_no': invoice.invoice_no, 'invoice_date': invoice.document_date,
            'invoice_total': invoice_total, 'seller_open': seller_open,
            'bill_id': str(bill.pk) if bill else '', 'bill_no': link.bill_no or (bill.bill_no if bill else ''),
            'bill_status': bill.get_status_display() if bill else '', 'bill_total': bill_total,
            'buyer_open': buyer_open, 'difference': difference, 'reason': reason,
            'link_status': link.status,
        })

    # Money the seller holds from the buyer but has not matched: the buyer's due-to already fell,
    # the seller's due-from has not.
    for credit in unapplied_credits(seller, customer, as_of):
        amount = _m(credit['free_base'])
        if credit['kind'] == 'credit_note':
            # A credit on an invoice that was already paid: the buyer holds the same as a supplier credit.
            result.credits.append({'side': 'seller', 'company': seller.company_name, 'number': credit['number'],
                                   'date': credit['date'], 'amount': amount, 'reason': UNAPPLIED_CREDIT})
            other_excess -= amount
            continue
        result.receipts.append({'number': credit['number'], 'date': credit['date'], 'amount': amount,
                                'reason': UNMATCHED_RECEIPT})
        explained[UNMATCHED_RECEIPT] -= amount
    # The buyer's supplier credit and the seller's unused credit note are the same credit on two sides;
    # what is left over is the buyer paying beyond the bill (cash the seller has not matched), or the reverse.
    if other_excess > ZERO:
        explained[CASH_IN_TRANSIT.split(':')[0]] += other_excess
    elif other_excess < ZERO:
        explained[UNAPPLIED_CREDIT.split(':')[0]] += other_excess

    seller_docs = sum((r['seller_open'] for r in result.rows), ZERO) - sum(
        (c['amount'] for c in result.credits if c['side'] == 'seller'), ZERO)
    buyer_docs = sum((r['buyer_open'] for r in result.rows), ZERO) - sum(
        (c['amount'] for c in result.credits if c['side'] == 'buyer'), ZERO)
    result.totals = {
        'seller_due_from': seller_docs, 'buyer_due_to': buyer_docs, 'difference': seller_docs - buyer_docs,
        'unmatched_receipts': sum((r['amount'] for r in result.receipts), ZERO),
        'seller_ledger_posted': ledger_balance(relation.due_from_account, as_of),
        'seller_ledger_all': ledger_balance(relation.due_from_account, as_of, LIVE_ENTRY),
        # Due-to is a liability: shown as a positive amount owed.
        'buyer_ledger_posted': -ledger_balance(relation.due_to_account, as_of),
        'buyer_ledger_all': -ledger_balance(relation.due_to_account, as_of, LIVE_ENTRY),
    }
    result.totals['ledger_difference'] = result.totals['seller_ledger_all'] - result.totals['buyer_ledger_all']
    result.reasons = [{'reason': k, 'amount': v} for k, v in explained.items() if v]
    return result


# ── I-04 elimination ────────────────────────────────────────────────────────────────────────────

@dataclass
class Elimination:
    relation: object
    date_from: date
    date_to: date
    invoices: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    unrealised: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    totals: dict = field(default_factory=dict)


def _invoice_cost(invoice):
    """Seller cost of what the invoice billed: each line's share of its delivery line's cost."""
    cost = ZERO
    for line in invoice.lines.select_related('delivery_line'):
        dl = line.delivery_line
        if dl is None or not dl.quantity:
            continue
        cost += (dl.total_cost or ZERO) * line.quantity / dl.quantity
    return _m(cost)


def _bill_net(bill):
    """Buyer purchase cost on the bill: before VAT and AIT, in base currency."""
    net = (bill.gross_amount or ZERO) - (bill.discount_amount or ZERO)
    return _m(net * (bill.exchange_rate or 1))


def _on_hand(company, item, as_of):
    from inventory_management.stock_management.models import InventoryStockLedger
    t = InventoryStockLedger.objects.filter(company=company, item=item, date__lte=as_of) \
        .aggregate(i=Sum('quantity_in'), o=Sum('quantity_out'))
    return (t['i'] or ZERO) - (t['o'] or ZERO)


def unrealised_profit(relation, as_of):
    """
    An estimate of the seller's margin still held in the buyer's stock at ``as_of``.

    Per buyer item: what arrived on approved IC receipts by ``as_of``, capped at what the buyer has
    on hand then (stock is assumed to leave oldest-first, so IC goods are the last to go), times
    the seller's average margin per unit on its IC invoices for the matching item.
    """
    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem
    received = defaultdict(lambda: ZERO)
    seller_item_of = {}
    for row in (GoodsReceiptNoteLineItem.objects
                .filter(grn__intercompany_links__order_link__relation=relation, grn__status='APPROVED',
                        grn__receive_date__lte=as_of)
                .select_related('po_line_item__item', 'po_line_item__intercompany_line__sales_order_line__item')):
        po_line = row.po_line_item
        link = getattr(po_line, 'intercompany_line', None)
        if link is None:
            continue
        received[po_line.item] += row.received_quantity or ZERO
        seller_item_of[po_line.item] = link.sales_order_line.item

    margin = defaultdict(lambda: [ZERO, ZERO])  # seller item -> [margin, quantity]
    for link in _invoice_links(relation).filter(invoice__status='POSTED', invoice__document_date__lte=as_of):
        rate = link.invoice.exchange_rate or Decimal('1')
        for line in link.invoice.lines.select_related('delivery_line'):
            dl = line.delivery_line
            if dl is None or not dl.quantity:
                continue
            cost = (dl.total_cost or ZERO) * line.quantity / dl.quantity
            margin[line.item_id][0] += (line.net_amount or ZERO) * rate - cost
            margin[line.item_id][1] += line.quantity

    rows = []
    for buyer_item, qty_in in received.items():
        on_hand = _on_hand(relation.buyer_company, buyer_item, as_of)
        held = max(ZERO, min(qty_in, on_hand))
        seller_item = seller_item_of[buyer_item]
        total_margin, qty = margin.get(seller_item.pk, (ZERO, ZERO))
        per_unit = (total_margin / qty) if qty else ZERO
        # A loss on an IC sale is not deferred: it may mean the goods are worth less (IFRS 10 B86(c)).
        rows.append({'item': buyer_item.name, 'sku': buyer_item.sku, 'received': qty_in, 'on_hand': on_hand,
                     'held': held, 'margin_per_unit': _m(per_unit), 'unrealised': _m(held * max(ZERO, per_unit)),
                     'note': 'Sold at a loss: not deferred, review for impairment' if per_unit < 0 else ''})
    return sorted(rows, key=lambda r: r['sku'] or r['item'])


def eliminate(relation, date_from, date_to):
    result = Elimination(relation, date_from, date_to)
    revenue = cost = purchases = ZERO
    for link in _invoice_links(relation).filter(invoice__status='POSTED',
                                                invoice__document_date__range=(date_from, date_to)) \
            .order_by('invoice__document_date', 'invoice__invoice_no'):
        invoice, bill = link.invoice, link.vendor_bill
        rate = invoice.exchange_rate or Decimal('1')
        inv_revenue = _m(invoice.net_amount * rate)
        inv_cost = _invoice_cost(invoice)
        booked = bill is not None and bill.status == 'POSTED'
        bill_net = _bill_net(bill) if booked else ZERO
        revenue += inv_revenue
        cost += inv_cost
        purchases += bill_net
        result.invoices.append({
            'invoice_no': invoice.invoice_no, 'invoice_date': invoice.document_date, 'revenue': inv_revenue,
            'cost': inv_cost, 'margin': inv_revenue - inv_cost,
            'bill_no': link.bill_no or (bill.bill_no if bill else ''),
            'bill_status': bill.get_status_display() if bill else 'Not billed', 'purchases': bill_net,
            'timing': inv_revenue - bill_net})

    # Returns and price claims in the period take back what the sales put in: the seller's credit note
    # (revenue before VAT), the received goods' cost, and what the buyer's debit note took off its bills.
    for r_link in _return_links(relation).order_by('created_at'):
        dn, note, sales_return = r_link.debit_note, r_link.credit_note, r_link.sales_return
        dn_date = _debit_note_date(dn)
        in_period = date_from <= dn_date <= date_to
        rev = _m(note.net_amount * (note.exchange_rate or 1)) \
            if _note_posted(note, date_to) and note.document_date >= date_from else ZERO
        back = _m(sales_return.total_cost) if sales_return is not None and sales_return.status == 'RECEIVED' \
            and date_from <= sales_return.return_date <= date_to else ZERO
        bought = _m(sum(_buyer_credits(dn, 'goods_base').values(), ZERO)) if in_period else ZERO
        if not (rev or back or bought):
            continue
        revenue -= rev
        cost -= back
        purchases -= bought
        result.returns.append({
            'debit_note_no': dn.debit_note_no, 'debit_note_date': dn_date, 'reason_type': dn.get_reason_type_display(),
            'note_no': r_link.note_no, 'revenue': -rev, 'cost': -back, 'margin': back - rev,
            'purchases': -bought, 'timing': bought - rev})

    balances = reconcile(relation, date_to).totals
    due_from, due_to = balances['seller_ledger_all'], balances['buyer_ledger_all']
    result.unrealised = unrealised_profit(relation, date_to)
    unrealised = sum((r['unrealised'] for r in result.unrealised), ZERO)

    seller, buyer = relation.company.company_name, relation.buyer_company.company_name
    ic_revenue = relation.ic_revenue_account
    entries = [
        {'step': 1, 'company': seller, 'account': ic_revenue.code + ' ' + ic_revenue.name if ic_revenue
         else 'Sales revenue on IC invoices', 'debit': revenue, 'credit': ZERO,
         'note': 'Remove inter-company sales'},
        {'step': 1, 'company': buyer, 'account': 'Cost of sales / purchases of IC goods', 'debit': ZERO,
         'credit': revenue, 'note': 'Remove the matching inter-company purchase cost'},
        {'step': 2, 'company': buyer, 'account': f'{relation.due_to_account.code} {relation.due_to_account.name}',
         'debit': min(due_from, due_to), 'credit': ZERO, 'note': 'Offset inter-company balances'},
        {'step': 2, 'company': seller,
         'account': f'{relation.due_from_account.code} {relation.due_from_account.name}', 'debit': ZERO,
         'credit': min(due_from, due_to), 'note': 'Offset inter-company balances'},
    ]
    if unrealised:
        entries += [
            {'step': 3, 'company': seller, 'account': 'Cost of sales', 'debit': unrealised, 'credit': ZERO,
             'note': 'Defer the margin still in the buyer\'s stock (estimate)'},
            {'step': 3, 'company': buyer, 'account': 'Inventory', 'debit': ZERO, 'credit': unrealised,
             'note': 'Carry IC stock at the group\'s cost (estimate)'},
        ]
    result.entries = [e for e in entries if e['debit'] or e['credit']]
    result.totals = {
        'revenue': revenue, 'cost': cost, 'margin': revenue - cost, 'purchases': purchases,
        'timing': revenue - purchases, 'due_from': due_from, 'due_to': due_to,
        'balance_difference': due_from - due_to, 'unrealised': unrealised,
    }
    return result


def relations_for(company, user_companies=None):
    """Relations where ``company`` sells or buys, limited to pairs the user can see both sides of."""
    from accounting.intercompany.models import IntercompanyRelation
    qs = IntercompanyRelation.objects.filter(Q(company=company) | Q(buyer_company=company)) \
        .select_related('company', 'buyer_company', 'seller_customer', 'due_from_account', 'due_to_account',
                        'ic_revenue_account')
    if user_companies is not None:
        allowed = {str(getattr(c, 'id', c)) for c in user_companies}
        qs = [r for r in qs if str(r.company_id) in allowed and str(r.buyer_company_id) in allowed]
    return list(qs)
