"""
A supplier's statement of account, built from dated documents (base currency).

Balance = what we owe the supplier. Positive: we owe them. Negative: they hold our money
(an advance not yet used, or a credit they owe back).

  + Bill                      total payable, on the supplier invoice date
  − Payment                   the whole amount (bills paid + any advance + AIT withheld on it)
  − Debit note                credit put on a posted bill
  + AIT released              an advance adjustment that released AIT withheld twice (bill + advance)
  − Opening advance           advance paid before go-live, brought in by the backfill command
  + Refund received           the supplier returned an advance / credit
  Reversals mirror the original on the date they happened, so a past "as at" date shows the
  position as it truly was then.

An advance adjustment moves money between the supplier's advance and their bill — both sides of
the same supplier — so it changes the balance only by the AIT it releases; it is still listed.

Tie-out: at the end of time the closing balance equals Σ open bills − Σ open advances −
Σ open AP credits (see ``document_position``); ``reconcile_vendor_subledger`` checks the GL side.
"""
from datetime import date

from django.utils import timezone
from decimal import Decimal

_ZERO = Decimal('0')

KIND_ORDER = {'OPENING_ADVANCE': 0, 'BILL': 1, 'DEBIT_NOTE': 2, 'ADJUSTMENT': 3, 'PAYMENT': 4,
              'REFUND': 5, 'REVERSAL': 6}
KIND_LABEL = {'OPENING_ADVANCE': 'Opening advance', 'BILL': 'Bill', 'DEBIT_NOTE': 'Debit note',
              'ADJUSTMENT': 'Advance adjusted', 'PAYMENT': 'Payment', 'REFUND': 'Refund received',
              'REVERSAL': 'Reversal'}


def _event(on, kind, doc, description, charge=_ZERO, credit=_ZERO):
    return {'date': on, 'kind': kind, 'type': KIND_LABEL[kind], 'document': doc,
            'description': description, 'charge': charge, 'credit': credit}


def _reversal_date(history_qs, status, fallback):
    entry = history_qs.filter(to_status=status).order_by('-acted_at').first()
    return timezone.localdate(entry.acted_at) if entry else fallback


def supplier_events(company, supplier, date_to=None):
    """Every dated movement on the supplier's account up to ``date_to`` (inclusive), in order."""
    from django.contrib.contenttypes.models import ContentType
    from accounting.payment_management.models import Payment, PaymentStatus, PaymentType
    from accounting.receipt_management.models import ReceiptAllocation, ReceiptStatus, ReceiptType
    from procurement.purchase_debit_note.models import ProcurementDebitNoteLineItem, DebitNoteStatus
    from procurement.vendor_bill.models import VendorBill, BillStatus
    from procurement.vendor_advance.models import (
        VendorAdvance, VendorAdjustmentLine, VendorCreditSource, AdjustmentStatus,
    )

    events = []
    bills = VendorBill.objects.filter(company=company, supplier=supplier,
                                      status__in=(BillStatus.POSTED, BillStatus.REVERSED))
    rate_of = {}
    for bill in bills:
        rate = bill.exchange_rate or Decimal('1')
        rate_of[str(bill.pk)] = rate
        amount = (bill.total_payable or _ZERO) * rate
        events.append(_event(bill.supplier_invoice_date, 'BILL', bill.bill_no,
                             f'Invoice {bill.supplier_invoice_no}' + (f' · PO {bill.purchase_order.po_no}'
                                                                      if bill.purchase_order_id else ''),
                             charge=amount))
        if bill.status == BillStatus.REVERSED:
            events.append(_event(timezone.localdate(bill.last_updated_at), 'REVERSAL', bill.bill_no, 'Bill reversed', credit=amount))

    payments = Payment.objects.filter(company=company, supplier=supplier, payment_type=PaymentType.VENDOR,
                                      status__in=(PaymentStatus.POSTED, PaymentStatus.REVERSED)
                                      ).prefetch_related('allocations__vendor_bill')
    for payment in payments:
        amount = (payment.amount or _ZERO) * (payment.fx_rate or Decimal('1'))
        paid_bills = ', '.join(a.vendor_bill.bill_no for a in payment.allocations.all() if a.vendor_bill_id)
        parts = [payment.get_payment_method_display()]
        if paid_bills:
            parts.append(f'bills {paid_bills}')
        if payment.advance_amount:
            parts.append(f'advance {payment.advance_amount}')
        if payment.withheld_ait:
            parts.append(f'AIT withheld {payment.withheld_ait}')
        events.append(_event(payment.payment_date, 'PAYMENT', payment.payment_no, ' · '.join(parts), credit=amount))
        if payment.status == PaymentStatus.REVERSED:
            events.append(_event(_reversal_date(payment.status_history, PaymentStatus.REVERSED, payment.payment_date),
                                 'REVERSAL', payment.payment_no, 'Payment reversed', charge=amount))

    for dn_line in ProcurementDebitNoteLineItem.objects.filter(
        debit_note__company=company, debit_note__supplier=supplier, debit_note__status=DebitNoteStatus.POSTED,
    ).select_related('debit_note__journal_entry'):
        credit = sum((Decimal(str(c.get('amount') or 0)) * rate_of.get(str(c.get('vendor_bill')), Decimal('1'))
                      for c in (dn_line.bill_credits or [])), _ZERO)
        if credit:
            note = dn_line.debit_note
            when = note.journal_entry.date if note.journal_entry_id else timezone.localdate(note.created_at)
            events.append(_event(when, 'DEBIT_NOTE', note.debit_note_no, 'Return / price credit on billed goods',
                                 credit=credit))

    for line in VendorAdjustmentLine.objects.filter(
        adjustment__company=company, adjustment__supplier=supplier,
        adjustment__status__in=(AdjustmentStatus.POSTED, AdjustmentStatus.REVERSED),
    ).select_related('adjustment', 'advance', 'vendor_bill'):
        adj = line.adjustment
        released = (line.ait_released or _ZERO) * (line.vendor_bill.exchange_rate or Decimal('1'))
        text = (f'{line.advance.advance_no} → {line.vendor_bill.bill_no}: {line.amount}'
                + (f' (AIT withheld twice, {line.ait_released} released)' if line.ait_released else ''))
        events.append(_event(adj.adjustment_date, 'ADJUSTMENT', adj.adjustment_no, text, charge=released))
        if adj.status == AdjustmentStatus.REVERSED:
            events.append(_event(timezone.localdate(adj.reversed_at) if adj.reversed_at else adj.adjustment_date,
                                 'REVERSAL', adj.adjustment_no, 'Adjustment reversed', credit=released))

    for credit in VendorAdvance.objects.filter(company=company, supplier=supplier, source=VendorCreditSource.OPENING):
        events.append(_event(credit.advance_date, 'OPENING_ADVANCE', credit.advance_no,
                             credit.remarks or 'Opening advance', credit=credit.amount * (credit.fx_rate or 1)))

    ct = ContentType.objects.get_for_model(VendorAdvance)
    credit_ids = [str(pk) for pk in VendorAdvance.objects.filter(company=company, supplier=supplier)
                  .values_list('pk', flat=True)]
    for alloc in ReceiptAllocation.objects.filter(
        target_content_type=ct, target_object_id__in=credit_ids,
        receipt__receipt_type=ReceiptType.SUPPLIER_REFUND,
        receipt__status__in=(ReceiptStatus.POSTED, ReceiptStatus.REVERSED),
    ).select_related('receipt'):
        receipt = alloc.receipt
        amount = alloc.allocated_amount * (receipt.fx_rate or Decimal('1'))
        events.append(_event(receipt.receipt_date, 'REFUND', receipt.receipt_no, 'Supplier returned advance / credit',
                             charge=amount))
        if receipt.status == ReceiptStatus.REVERSED:
            events.append(_event(_reversal_date(receipt.status_history, ReceiptStatus.REVERSED, receipt.receipt_date),
                                 'REVERSAL', receipt.receipt_no, 'Refund reversed', credit=amount))

    if date_to is not None:
        events = [e for e in events if e['date'] <= date_to]
    events.sort(key=lambda e: (e['date'], KIND_ORDER[e['kind']], e['document']))
    return events


def document_position(company, supplier):
    """Σ open bills − Σ open advances − Σ open AP credits, today (base currency)."""
    from procurement.vendor_bill.models import VendorBill, BillStatus
    from procurement.vendor_advance.models import VendorAdvance
    open_bills = sum((b.open_amount * (b.exchange_rate or 1) for b in VendorBill.objects.filter(
        company=company, supplier=supplier, status=BillStatus.POSTED)), _ZERO)
    credits = sum((c.balance * (c.fx_rate or 1) for c in VendorAdvance.objects.filter(
        company=company, supplier=supplier, status__in=('OPEN', 'PARTIAL'))), _ZERO)
    return open_bills - credits


def gl_position(company, supplier, on_or_before=None):
    """AP (credit balance) − Supplier Advance (debit balance) for the supplier, POSTED vouchers."""
    from django.contrib.contenttypes.models import ContentType
    from django.db.models import Sum
    from accounting.models import JournalLine
    from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType
    from procurement.purchase_payable.models import ProcurementAccountingConfig
    from supplier_management.models import Vendor
    config = ProcurementAccountingConfig.objects.filter(company=company).first()
    entity = SubsidiaryEntity.objects.filter(
        company=company, content_type=ContentType.objects.get_for_model(Vendor), object_id=str(supplier.pk),
        entity_type=SubsidiaryEntityType.SUPPLIER).first()
    if config is None or entity is None:
        return None
    total = _ZERO
    for account_id, sign in ((config.grni_ap_account_id, 1), (config.supplier_advance_account_id, -1)):
        if not account_id:
            continue
        lines = JournalLine.objects.filter(entry__company=company, entry__status='POSTED',
                                           account_id=account_id, subsidiary_entity=entity)
        if on_or_before:
            lines = lines.filter(entry__date__lte=on_or_before)
        agg = lines.aggregate(d=Sum('debit'), c=Sum('credit'))
        total += sign * ((agg['c'] or _ZERO) - (agg['d'] or _ZERO))
    return total


def statement(company, supplier, date_from, date_to=None):
    """Opening balance at ``date_from``, the period's movements with running balance, closing."""
    date_to = date_to or date.today()
    events = supplier_events(company, supplier, date_to)
    opening = sum((e['charge'] - e['credit'] for e in events if e['date'] < date_from), _ZERO)
    balance = opening
    rows = []
    for event in events:
        if event['date'] < date_from:
            continue
        balance += event['charge'] - event['credit']
        rows.append({**event, 'balance': balance})
    return {'opening': opening, 'rows': rows, 'closing': balance,
            'charges': sum((r['charge'] for r in rows), _ZERO),
            'credits': sum((r['credit'] for r in rows), _ZERO)}
