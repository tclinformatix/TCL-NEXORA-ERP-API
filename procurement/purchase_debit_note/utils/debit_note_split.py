"""
Where a supplier debit note lands, per line (base currency).

A return or price adjustment is a claim on the supplier. Which account carries the claim depends
on whether the supplier has already billed the goods:

  not yet billed  → Dr GR-IR clearing, at what the receipt credited for them. The later bill then
                    clears only what is still open (po_costing.bill_line_expected mirrors this).
  already billed  → Dr supplier AP for the billed value of those goods, with the bill's VAT
                    reclaimed (Cr input VAT) and its AIT released (Dr AIT payable); the bill's
                    open amount drops by the same credit (VendorBill.credited_amount).

The stock leaves at its warehouse value (Cr inventory). Anything in that value the supplier does
not refund — third-party freight on returned goods, an invoice-vs-PO price difference — is the
variance, booked to the rejected-goods loss account (or purchase price variance).

Scrap is not a supplier claim and does not come through here.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from procurement.purchase_order.utils.po_costing import (
    allocate, debit_note_relief, grn_line_clearing_total, q3,
)

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')


def _posted_bill_lines(grn_line):
    from procurement.vendor_bill.models import BillStatus, ChargeType, VendorBillLineItem
    return list(
        VendorBillLineItem.objects.filter(
            grn_line=grn_line, charge_type=ChargeType.GOODS, vendor_bill__status=BillStatus.POSTED,
        ).select_related('vendor_bill', 'vat_tax_code', 'ait_tax_code')
        .order_by('-vendor_bill__created_at', '-line_no')
    )


def _credited_quantities(grn_line, exclude_debit_note_id):
    """Bill line id → quantity already credited by posted debit notes."""
    from procurement.purchase_debit_note.models import DebitNoteStatus, ProcurementDebitNoteLineItem
    credited = {}
    for line in ProcurementDebitNoteLineItem.objects.filter(
        grn_line=grn_line, debit_note__status=DebitNoteStatus.POSTED,
    ).exclude(debit_note_id=exclude_debit_note_id):
        for credit in line.bill_credits or []:
            key = str(credit.get('bill_line'))
            credited[key] = credited.get(key, _ZERO) + Decimal(str(credit.get('quantity') or 0))
    return credited


def _tax_accounts(bill_line):
    vat = bill_line.vat_tax_code.gl_account_id if bill_line.vat_tax_code_id else None
    ait = bill_line.ait_tax_code.gl_account_id if bill_line.ait_tax_code_id else None
    return vat, ait


def _credit(bill_line, quantity, goods_base, vat_base, ait_base):
    rate = Decimal(bill_line.vendor_bill.exchange_rate or 1)
    amount_base = goods_base + vat_base - ait_base
    vat_account, ait_account = _tax_accounts(bill_line)
    return {
        'vendor_bill': str(bill_line.vendor_bill_id),
        'bill_no': bill_line.vendor_bill.bill_no,
        'bill_line': str(bill_line.pk),
        'quantity': str(q3(quantity)),
        'goods_base': str(goods_base),
        'vat_base': str(vat_base),
        'ait_base': str(ait_base),
        'vat_account': vat_account,
        'ait_account': ait_account,
        'amount_base': str(amount_base),
        'amount': str(q3(amount_base / rate)),
    }


def split_debit_note_line(line, stock_value):
    """
    ``{'clearing', 'ap', 'vat', 'ait', 'variance', 'bill_credits'}`` for one debit note line whose
    stock movement was worth ``stock_value`` (base). ``ap`` is net: goods + VAT − AIT.
    """
    from procurement.purchase_debit_note.models import DebitNoteReasonType

    debit_note = line.debit_note
    grn_line = line.grn_line
    received = grn_line.received_quantity or _ZERO
    stock_value = q3(stock_value)

    bill_lines = _posted_bill_lines(grn_line)
    billed_qty = sum((Decimal(b.billed_quantity or 0) for b in bill_lines), _ZERO)
    relief = debit_note_relief(grn_line, exclude_debit_note_id=debit_note.pk)
    posted_returned = relief['posted_return_qty']
    credited = _credited_quantities(grn_line, debit_note.pk)

    from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
    booked = grn_line_clearing_total(grn_line)
    relieved = relief['posted_clearing'] + sum(
        (VendorBillService.line_clearing_base(b) for b in bill_lines), _ZERO,
    )

    clearing = _ZERO
    credits = []

    if debit_note.reason_type == DebitNoteReasonType.RETURN:
        qty = line.quantity or _ZERO
        unbilled_room = max(_ZERO, received - billed_qty - posted_returned)
        qty_unbilled = min(qty, unbilled_room)
        qty_billed = qty - qty_unbilled
        if qty_unbilled > _ZERO and received > _ZERO:
            if billed_qty + posted_returned + qty_unbilled >= received:
                clearing = q3(booked - relieved)          # the last of the line: no residue
            else:
                clearing = q3(booked * qty_unbilled / received)
        remaining = qty_billed
        for bill_line in bill_lines:
            if remaining <= _ZERO:
                break
            billed = Decimal(bill_line.billed_quantity or 0)
            room = billed - credited.get(str(bill_line.pk), _ZERO)
            take = min(remaining, room)
            if take <= _ZERO or billed <= _ZERO:
                continue
            rate = Decimal(bill_line.vendor_bill.exchange_rate or 1)
            goods = q3(Decimal(bill_line.line_total or 0) * take / billed * rate)
            vat = q3(Decimal(bill_line.vat_amount or 0) * take / billed * rate)
            ait = q3(Decimal(bill_line.ait_amount or 0) * take / billed * rate)
            credits.append(_credit(bill_line, take, goods, vat, ait))
            remaining -= take
        if remaining > _ZERO:
            raise ValidationError(
                f'{debit_note.debit_note_no} line {line.line_no}: returning {qty} but only '
                f'{qty - remaining} of GRN line {grn_line.line_no} is still with us to return.'
            )
    else:  # PRICE_ADJUSTMENT — value only, shared between the unbilled and billed goods
        amount = stock_value
        live_qty = received - posted_returned
        billed_part = min(_billed_share(billed_qty, live_qty), Decimal('1'))
        billed_value = q3(amount * billed_part)
        clearing = amount - billed_value
        if billed_value > _ZERO:
            shares = allocate(billed_value, [Decimal(b.billed_quantity or 0) for b in bill_lines])
            for bill_line, share in zip(bill_lines, shares):
                if share <= _ZERO:
                    continue
                vat = q3(share * Decimal(bill_line.vat_percentage or 0) / _HUNDRED)
                ait = q3(share * Decimal(bill_line.ait_percentage or 0) / _HUNDRED)
                credits.append(_credit(bill_line, _ZERO, share, vat, ait))

    vat_total = sum((Decimal(c['vat_base']) for c in credits), _ZERO)
    ait_total = sum((Decimal(c['ait_base']) for c in credits), _ZERO)
    ap_total = sum((Decimal(c['amount_base']) for c in credits), _ZERO)
    # Dr clearing + Dr AP + Dr AIT + Dr variance = Cr stock + Cr VAT
    variance = q3(stock_value + vat_total - clearing - ap_total - ait_total)
    return {
        'clearing': q3(clearing), 'ap': q3(ap_total), 'vat': q3(vat_total), 'ait': q3(ait_total),
        'variance': variance, 'bill_credits': credits,
    }


def _billed_share(billed_qty, live_qty):
    """Billed share of the goods still with us (1 when nothing is left unbilled)."""
    if live_qty <= _ZERO:
        return Decimal('1')
    return billed_qty / live_qty
