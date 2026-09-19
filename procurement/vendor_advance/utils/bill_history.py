"""
A bill's settlement story, in date order, with the running balance — what the paper R/A sheet
tracks by hand ("Paid 7/1/26 15,00,000 → 47,42,880 …").

Events (bill currency):
  BILL        + total payable, on the supplier invoice date
  PAYMENT     − allocated amount of each POSTED payment (payment no, method, cheque)
  REVERSAL    + the same amount, when that payment was later reversed (it stays visible)
  ADJUSTMENT  − AP settled by each POSTED Vendor Adjustment line (advance / credit used, AIT released)
  DEBIT NOTE  − credit a POSTED debit note put on the bill
Pending documents (payments / adjustments not yet posted) are listed separately: they reserve
part of the bill but have not changed what it owes.

The closing balance equals the bill's open amount unless credits went past it, in which case the
excess shows as a negative balance (money the supplier owes back — see the AP credit).
"""
from decimal import Decimal

from django.utils import timezone

_ZERO = Decimal('0')


def bill_settlement_history(bill):
    from accounting.payment_management.models import PaymentAllocation, PaymentStatus, IN_FLIGHT_PAYMENT_STATUSES
    from procurement.vendor_advance.models import VendorAdjustmentLine, AdjustmentStatus, IN_FLIGHT_ADJUSTMENT_STATUSES
    from procurement.purchase_debit_note.models import ProcurementDebitNoteLineItem, DebitNoteStatus

    events = [{
        'date': bill.supplier_invoice_date, 'kind': 'BILL', 'document': bill.bill_no, 'document_id': str(bill.pk),
        'description': f'Supplier invoice {bill.supplier_invoice_no}', 'amount': bill.total_payable or _ZERO,
    }]
    pending = []

    allocations = PaymentAllocation.objects.filter(vendor_bill=bill).select_related('payment__cheque')
    for alloc in allocations:
        payment = alloc.payment
        cheque = getattr(payment.cheque, 'cheque_number', '') if payment.cheque_id else ''
        detail = f'{payment.get_payment_method_display()}' + (f' · Cheque {cheque}' if cheque else '') \
            + (' · oldest-first' if payment.allocation_strategy == 'FIFO' else '')
        if payment.status in (PaymentStatus.POSTED, PaymentStatus.REVERSED):
            events.append({'date': payment.payment_date, 'kind': 'PAYMENT', 'document': payment.payment_no,
                           'document_id': str(payment.pk), 'description': detail, 'amount': -alloc.allocated_amount})
        if payment.status == PaymentStatus.REVERSED:
            reversed_on = payment.status_history.filter(to_status=PaymentStatus.REVERSED).order_by('-acted_at').first()
            events.append({'date': timezone.localdate(reversed_on.acted_at) if reversed_on else payment.payment_date,
                           'kind': 'REVERSAL', 'document': payment.payment_no, 'document_id': str(payment.pk),
                           'description': 'Payment reversed', 'amount': alloc.allocated_amount})
        if payment.status in IN_FLIGHT_PAYMENT_STATUSES:
            pending.append({'kind': 'PAYMENT', 'document': payment.payment_no, 'document_id': str(payment.pk),
                            'status': payment.status, 'amount': alloc.allocated_amount, 'date': payment.payment_date})

    for line in VendorAdjustmentLine.objects.filter(vendor_bill=bill).select_related('adjustment', 'advance'):
        adj = line.adjustment
        detail = f'{line.advance.advance_no} ({line.advance.get_kind_display()})' + (
            f' · AIT released {line.ait_released}' if line.ait_released else '')
        if adj.status in (AdjustmentStatus.POSTED, AdjustmentStatus.REVERSED):
            events.append({'date': adj.adjustment_date, 'kind': 'ADJUSTMENT', 'document': adj.adjustment_no,
                           'document_id': str(adj.pk), 'description': detail, 'amount': -line.ap_settled})
        if adj.status == AdjustmentStatus.REVERSED:
            events.append({'date': timezone.localdate(adj.reversed_at) if adj.reversed_at else adj.adjustment_date,
                           'kind': 'REVERSAL', 'document': adj.adjustment_no, 'document_id': str(adj.pk),
                           'description': 'Adjustment reversed', 'amount': line.ap_settled})
        if adj.status in IN_FLIGHT_ADJUSTMENT_STATUSES:
            pending.append({'kind': 'ADJUSTMENT', 'document': adj.adjustment_no, 'document_id': str(adj.pk),
                            'status': adj.status, 'amount': line.ap_settled, 'date': adj.adjustment_date})

    bill_id = str(bill.pk)
    for dn_line in ProcurementDebitNoteLineItem.objects.filter(
        debit_note__status=DebitNoteStatus.POSTED, bill_credits__contains=[{'vendor_bill': bill_id}],
    ).select_related('debit_note__journal_entry'):
        amount = sum((Decimal(str(c.get('amount') or 0)) for c in (dn_line.bill_credits or [])
                      if str(c.get('vendor_bill')) == bill_id), _ZERO)
        if amount:
            note = dn_line.debit_note
            when = note.journal_entry.date if note.journal_entry_id else timezone.localdate(note.created_at)
            events.append({'date': when, 'kind': 'DEBIT_NOTE', 'document': note.debit_note_no,
                           'document_id': str(note.pk), 'description': 'Supplier credit (return / price)',
                           'amount': -amount})

    order = {'BILL': 0, 'DEBIT_NOTE': 1, 'ADJUSTMENT': 2, 'PAYMENT': 3, 'REVERSAL': 4}
    events.sort(key=lambda e: (e['date'], order[e['kind']], e['document']))
    balance = _ZERO
    for event in events:
        balance += event['amount']
        event['balance'] = balance
    for row in events + pending:
        row['amount'] = str(row['amount'])
        if 'balance' in row:
            row['balance'] = str(row['balance'])
        row['date'] = row['date'].isoformat() if row.get('date') else None
    return {'events': events, 'pending': pending, 'closing_balance': str(balance)}
