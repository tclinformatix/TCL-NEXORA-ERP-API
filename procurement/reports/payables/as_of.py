"""
The payables position as it stood at a past date, rebuilt from dated documents.

The running totals on a bill (settled / credited / advance-adjusted) and on a GR-IR record
(billed) only describe today. For an "as at" date in the past they would count payments,
credits and bills that came later, and leave out a bill that has since been paid in full or
reversed. So both halves of the aging are rebuilt here from the documents' own dates — the same
dates the Vendor Statement and a bill's settlement history use, so all three agree:

  Bill               counts from its supplier invoice date, until the date it was reversed
  Payment            its allocation, from the payment date, until the payment was reversed
  Vendor Adjustment  AP settled, from the adjustment date, until it was reversed
  Debit note         credit on the bill, from the debit note's voucher date
  GR-IR record       what the GRN credited, from the receive date, until the GRN was reversed,
                     less what bills dated on or before the as-at date had billed against it

A reversal is dated by its reversing voucher. Amounts are base currency: bill reliefs are in the
bill's currency and relieve AP at the bill's rate (see ``bill_open_base``).
"""
from collections import defaultdict

from django.utils import timezone
from decimal import Decimal

_ZERO = Decimal('0')
_Q3 = Decimal('0.001')


def _voucher_reversal_date(entry, fallback):
    """The date an entry was reversed (its reversing voucher), else ``fallback``."""
    if entry is None:
        return fallback
    reversal = entry.reversals.order_by('date').first()
    return reversal.date if reversal else fallback


def _active_on(start, reversed_on, as_of):
    """In force at ``as_of``: started on or before it and not reversed by then."""
    return start is not None and start <= as_of and (reversed_on is None or reversed_on > as_of)


def _bill_reversal_dates(bills):
    from procurement.transaction_log.models import ProcurementTransactionLog
    from procurement.vendor_bill.models import BillStatus
    reversed_bills = [b for b in bills if b.status == BillStatus.REVERSED]
    logged = {}
    for row in (ProcurementTransactionLog.objects
                .filter(vendor_bill__in=reversed_bills, transaction_type='BILL_REVERSED')
                .values('vendor_bill_id', 'performed_at')):
        logged.setdefault(row['vendor_bill_id'], timezone.localdate(row['performed_at']))
    return {b.pk: _voucher_reversal_date(b.journal_entry, logged.get(b.pk, timezone.localdate(b.last_updated_at)))
            for b in reversed_bills}


def bills_in_force(company, as_of, supplier_id=None):
    """Bills that were in AP at ``as_of`` (posted by then, not yet reversed)."""
    from procurement.vendor_bill.models import VendorBill, BillStatus
    qs = VendorBill.objects.filter(
        company=company, status__in=(BillStatus.POSTED, BillStatus.REVERSED),
        supplier_invoice_date__lte=as_of,
    ).select_related('supplier', 'journal_entry')
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    bills = list(qs)
    reversed_on = _bill_reversal_dates(bills)
    return [b for b in bills if _active_on(b.supplier_invoice_date, reversed_on.get(b.pk), as_of)]


def bill_relief_as_of(bills, as_of):
    """Per bill id: payments + adjustments + debit notes in force at ``as_of`` (bill currency)."""
    from accounting.payment_management.models import PaymentAllocation, PaymentStatus, PaymentStatusHistory
    from procurement.vendor_advance.models import VendorAdjustmentLine, AdjustmentStatus
    from procurement.purchase_debit_note.models import ProcurementDebitNoteLineItem, DebitNoteStatus

    relief = defaultdict(lambda: _ZERO)
    if not bills:
        return relief
    bill_ids = [b.pk for b in bills]
    keys = {str(pk): pk for pk in bill_ids}

    allocations = list(PaymentAllocation.objects.filter(
        vendor_bill_id__in=bill_ids, payment__status__in=(PaymentStatus.POSTED, PaymentStatus.REVERSED),
        payment__payment_date__lte=as_of,
    ).select_related('payment__journal_entry'))
    reversed_payments = {a.payment_id for a in allocations if a.payment.status == PaymentStatus.REVERSED}
    history = {}
    for row in (PaymentStatusHistory.objects
                .filter(payment_id__in=reversed_payments, to_status=PaymentStatus.REVERSED)
                .values('payment_id', 'acted_at')):
        history.setdefault(row['payment_id'], timezone.localdate(row['acted_at']))
    for alloc in allocations:
        payment = alloc.payment
        reversed_on = (_voucher_reversal_date(payment.journal_entry, history.get(payment.pk, payment.payment_date))
                       if payment.status == PaymentStatus.REVERSED else None)
        if _active_on(payment.payment_date, reversed_on, as_of):
            relief[alloc.vendor_bill_id] += alloc.allocated_amount or _ZERO

    for line in VendorAdjustmentLine.objects.filter(
        vendor_bill_id__in=bill_ids,
        adjustment__status__in=(AdjustmentStatus.POSTED, AdjustmentStatus.REVERSED),
        adjustment__adjustment_date__lte=as_of,
    ).select_related('adjustment__journal_entry'):
        adj = line.adjustment
        reversed_on = None
        if adj.status == AdjustmentStatus.REVERSED:
            fallback = timezone.localdate(adj.reversed_at) if adj.reversed_at else adj.adjustment_date
            reversed_on = _voucher_reversal_date(adj.journal_entry, fallback)
        if _active_on(adj.adjustment_date, reversed_on, as_of):
            relief[line.vendor_bill_id] += line.ap_settled or _ZERO

    company_ids = {b.company_id for b in bills}
    for dn_line in ProcurementDebitNoteLineItem.objects.filter(
        debit_note__company_id__in=company_ids, debit_note__status=DebitNoteStatus.POSTED,
    ).select_related('debit_note__journal_entry'):
        note = dn_line.debit_note
        when = note.journal_entry.date if note.journal_entry_id else timezone.localdate(note.created_at)
        if when > as_of:
            continue
        for credit in dn_line.bill_credits or []:
            bill_id = keys.get(str(credit.get('vendor_bill')))
            if bill_id is not None:
                relief[bill_id] += Decimal(str(credit.get('amount') or 0))
    return relief


def bill_open_base_as_of(bill, relieved):
    """Base-currency balance AP carried for the bill, given its relief at the date."""
    rate = bill.exchange_rate or Decimal('1')
    return ((bill.total_payable_base or _ZERO) - relieved * rate).quantize(_Q3)


def gr_ir_open_as_of(company, as_of, supplier_id=None):
    """``[(record, open_base, receive_date)]``: goods received, not yet billed, at ``as_of``."""
    from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus
    from procurement.vendor_bill.models import VendorBillLineItem, ChargeType
    from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService

    qs = PurchasePayableRecord.objects.filter(
        company=company, grn__receive_date__lte=as_of,
    ).select_related('supplier', 'grn__journal_entry')
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    records = []
    for rec in qs:
        reversed_on = None
        if rec.status == PayableStatus.REVERSED:
            reversed_on = _voucher_reversal_date(rec.grn.journal_entry, timezone.localdate(rec.last_updated_at))
        if _active_on(rec.grn.receive_date, reversed_on, as_of):
            records.append(rec)
    if not records:
        return []

    billed = defaultdict(lambda: _ZERO)
    landed = defaultdict(lambda: _ZERO)
    # A GR-IR record belongs to one GRN; bill lines reach it through the GRN line they bill.
    record_of_grn = {rec.grn_id: rec.pk for rec in records}
    bills = {b.pk for b in bills_in_force(company, as_of, supplier_id)}
    for line in VendorBillLineItem.objects.filter(
        vendor_bill_id__in=bills, grn_line__grn_id__in=record_of_grn,
    ).select_related('vendor_bill', 'grn_line'):
        payable_id = record_of_grn[line.grn_line.grn_id]
        rate = Decimal(line.vendor_bill.exchange_rate or 1)
        if line.charge_type == ChargeType.GOODS:
            billed[payable_id] += VendorBillService.line_clearing_base(line, rate)
        else:
            landed[payable_id] += (Decimal(line.billed_quantity or _ZERO)
                                   * Decimal(line.invoice_unit_price or _ZERO) * rate).quantize(_Q3)

    result = []
    for rec in records:
        open_base = ((rec.clearing_amount or _ZERO) - billed[rec.pk]
                     + (rec.landed_cost_amount or _ZERO) - landed[rec.pk])
        if open_base > _ZERO:
            result.append((rec, open_base, rec.grn.receive_date))
    return result


def credit_balances_as_of(company, as_of, suppliers=None, projects=None):
    """
    ``[(credit, adjusted, refunded, balance)]`` for supplier advances / AP credits at ``as_of``
    (credit currency). Used and refunded amounts count only while the Vendor Adjustment or refund
    receipt was in force; an advance whose payment was reversed counts until that reversal.
    A VOID credit (a debit-note excess the supplier no longer owes) is left out: it carries no
    dated document of its own.
    """
    from django.contrib.contenttypes.models import ContentType
    from django.db.models import Q
    from accounting.payment_management.models import PaymentStatus, PaymentStatusHistory
    from accounting.receipt_management.models import ReceiptAllocation, ReceiptStatus, ReceiptType
    from procurement.vendor_advance.models import (
        VendorAdvance, VendorAdjustmentLine, VendorCreditStatus, AdjustmentStatus,
    )

    qs = (VendorAdvance.objects.filter(company=company, advance_date__lte=as_of)
          .exclude(status=VendorCreditStatus.VOID)
          .select_related('supplier', 'purchase_order', 'project', 'source_payment__journal_entry', 'source_bill'))
    if suppliers:
        qs = qs.filter(supplier__in=suppliers)
    if projects:
        qs = qs.filter(Q(project__in=projects) | Q(project__isnull=True))
    credits = []
    for credit in qs:
        reversed_on = None
        if credit.status == VendorCreditStatus.REVERSED:
            payment = credit.source_payment
            fallback = credit.advance_date
            if payment is not None and payment.status == PaymentStatus.REVERSED:
                row = (PaymentStatusHistory.objects.filter(payment=payment, to_status=PaymentStatus.REVERSED)
                       .order_by('-acted_at').values_list('acted_at', flat=True).first())
                fallback = timezone.localdate(row) if row else payment.payment_date
                reversed_on = _voucher_reversal_date(payment.journal_entry, fallback)
            else:
                reversed_on = fallback
        if _active_on(credit.advance_date, reversed_on, as_of):
            credits.append(credit)
    if not credits:
        return []

    ids = [c.pk for c in credits]
    adjusted = defaultdict(lambda: _ZERO)
    for line in VendorAdjustmentLine.objects.filter(
        advance_id__in=ids, adjustment__status__in=(AdjustmentStatus.POSTED, AdjustmentStatus.REVERSED),
        adjustment__adjustment_date__lte=as_of,
    ).select_related('adjustment__journal_entry'):
        adj = line.adjustment
        reversed_on = None
        if adj.status == AdjustmentStatus.REVERSED:
            fallback = timezone.localdate(adj.reversed_at) if adj.reversed_at else adj.adjustment_date
            reversed_on = _voucher_reversal_date(adj.journal_entry, fallback)
        if _active_on(adj.adjustment_date, reversed_on, as_of):
            adjusted[line.advance_id] += line.amount or _ZERO

    refunded = defaultdict(lambda: _ZERO)
    ct = ContentType.objects.get_for_model(VendorAdvance)
    by_key = {str(pk): pk for pk in ids}
    for alloc in ReceiptAllocation.objects.filter(
        target_content_type=ct, target_object_id__in=list(by_key),
        receipt__receipt_type=ReceiptType.SUPPLIER_REFUND,
        receipt__status__in=(ReceiptStatus.POSTED, ReceiptStatus.REVERSED),
        receipt__receipt_date__lte=as_of,
    ).select_related('receipt__journal_entry'):
        receipt = alloc.receipt
        reversed_on = None
        if receipt.status == ReceiptStatus.REVERSED:
            row = (receipt.status_history.filter(to_status=ReceiptStatus.REVERSED)
                   .order_by('-acted_at').values_list('acted_at', flat=True).first())
            reversed_on = _voucher_reversal_date(
                receipt.journal_entry, timezone.localdate(row) if row else receipt.receipt_date)
        if _active_on(receipt.receipt_date, reversed_on, as_of):
            refunded[by_key[alloc.target_object_id]] += alloc.allocated_amount or _ZERO

    return [(c, adjusted[c.pk], refunded[c.pk], (c.amount or _ZERO) - adjusted[c.pk] - refunded[c.pk])
            for c in credits]
