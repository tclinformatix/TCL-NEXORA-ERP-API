"""
Oldest-first (FIFO) allocation of a lump-sum vendor payment, and the vendor's position.

``AllocationPlanner.plan`` is read-only: it proposes; the caller creates / edits the payment with
the proposal and the normal validation runs again. Deterministic: the same inputs always give the
same allocations, in the same order.

Order ("oldest"): supplier invoice date, then the date the bill was created, then bill number —
the same date the AP aging report ages bills by, so "oldest" means one thing everywhere.

Per bill the planner takes at most what is *available*: open amount less what other in-flight
payments / adjustments already hold. Bills on payment hold are skipped (listed as skipped, with
the reason). Older bills fill completely; the last one it reaches may fill partly. Whatever is
left is the ``leftover`` the caller must either advance (with a PO / project) or not pay.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q

_ZERO = Decimal('0')


def fifo_key(bill):
    return (bill.supplier_invoice_date, bill.created_at, bill.bill_no)


class AllocationPlanner:

    def __init__(self, company, supplier, *, currency=None, exclude_payment_id=None):
        self.company = company
        self.supplier = supplier
        self.currency = currency
        self.exclude_payment_id = exclude_payment_id

    # ── candidate bills ──────────────────────────────────────────────────────
    def bills(self, *, projects=None, purchase_orders=None, include_bills=None, exclude_bills=None,
              items=None):
        """POSTED bills of the supplier with something open, in FIFO order, within the scope."""
        from procurement.vendor_bill.models import VendorBill, BillStatus
        qs = VendorBill.objects.filter(
            company=self.company, supplier=self.supplier, status=BillStatus.POSTED,
        ).select_related('purchase_order', 'currency')
        if self.currency is not None:
            qs = qs.filter(currency=self.currency)
        if purchase_orders:
            qs = qs.filter(purchase_order_id__in=list(purchase_orders))
        if include_bills:
            qs = qs.filter(pk__in=list(include_bills))
        if exclude_bills:
            qs = qs.exclude(pk__in=list(exclude_bills))
        if items:
            qs = qs.filter(line_items__item_id__in=list(items)).distinct()
        if projects:
            projects = [str(p) for p in projects]
            qs = qs.filter(
                Q(line_items__grn_line__grn__warehouse__project_id__in=projects)
                | Q(line_items__po_line__tagged_requisition_line__requisition__project_id__in=projects)
                | Q(purchase_order__requisition__requisition_no__project_id__in=projects)
            ).distinct()
        bills = [b for b in qs if b.open_amount > _ZERO]
        bills.sort(key=fifo_key)
        return bills

    # ── the plan ─────────────────────────────────────────────────────────────
    def plan(self, amount, *, pinned=None, skip=None, **scope):
        """
        Spread ``amount`` over the scoped bills, oldest first.

        ``pinned``: {bill_id: amount} the user fixed by hand — these are taken first (still capped
        at what the bill has available) and FIFO fills the rest.
        ``skip``: bill ids the user unticked — still listed (so they can be ticked again), never filled.

        Returns {'allocations': [...], 'skipped': [...], 'allocated', 'leftover', 'bills': [...]}
        where ``bills`` describes every candidate (for the UI's waterfall).
        """
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        amount = Decimal(str(amount or '0'))
        if amount < _ZERO:
            raise ValidationError('amount cannot be negative.')
        pinned = {str(k): Decimal(str(v)) for k, v in (pinned or {}).items() if Decimal(str(v or '0')) > _ZERO}
        skip = {str(b) for b in (skip or [])}

        bills = self.bills(**scope)
        reservations = APSettlementService.reservations([b.pk for b in bills], self.exclude_payment_id)
        rows, skipped = [], []
        for bill in bills:
            held = reservations.get(str(bill.pk), {})
            available = max(_ZERO, bill.open_amount - held.get('amount', _ZERO))
            rows.append({'bill': bill, 'available': available, 'reserved': held.get('amount', _ZERO),
                         'reserved_by': held.get('payments', [])})

        remaining = amount
        taken = {}
        # 1. user-pinned amounts
        for row in rows:
            want = pinned.get(str(row['bill'].pk))
            if want is None:
                continue
            take = min(want, row['available'], remaining)
            if take > _ZERO:
                taken[str(row['bill'].pk)] = take
                remaining -= take
        # 2. FIFO over the rest
        for row in rows:
            bill = row['bill']
            key = str(bill.pk)
            if key in pinned:
                continue
            if key in skip:
                skipped.append({'vendor_bill': key, 'bill_no': bill.bill_no, 'reason': 'Left out by you'})
                continue
            if bill.payment_hold:
                skipped.append({'vendor_bill': key, 'bill_no': bill.bill_no, 'reason': 'On payment hold'
                                + (f': {bill.hold_reason}' if bill.hold_reason else '')})
                continue
            if row['available'] <= _ZERO:
                if row['reserved'] > _ZERO:
                    skipped.append({'vendor_bill': key, 'bill_no': bill.bill_no,
                                    'reason': f"Held by {', '.join(row['reserved_by'])}"})
                continue
            if remaining <= _ZERO:
                continue
            take = min(row['available'], remaining)
            taken[key] = take
            remaining -= take

        allocations, described = [], []
        for row in rows:
            bill = row['bill']
            key = str(bill.pk)
            this = taken.get(key, _ZERO)
            described.append({
                'vendor_bill': key, 'bill_no': bill.bill_no, 'supplier_invoice_no': bill.supplier_invoice_no,
                'supplier_invoice_date': bill.supplier_invoice_date.isoformat() if bill.supplier_invoice_date else None,
                'po_no': getattr(bill.purchase_order, 'po_no', None),
                'total': str(bill.total_payable or _ZERO), 'paid': str(bill.settled_amount or _ZERO),
                'credited': str(bill.credited_amount or _ZERO),
                'adjusted': str(bill.advance_adjusted_amount or _ZERO),
                'open': str(bill.open_amount), 'reserved': str(row['reserved']), 'reserved_by': row['reserved_by'],
                'available': str(row['available']), 'this_payment': str(this),
                'after': str(bill.open_amount - row['reserved'] - this),
                'payment_hold': bill.payment_hold, 'hold_reason': bill.hold_reason,
                'ait_withheld_on_bill': str(bill.ait_amount or _ZERO),
                'pinned': key in pinned, 'skipped': key in skip,
            })
            if this > _ZERO:
                allocations.append({'vendor_bill': key, 'bill_no': bill.bill_no, 'allocated_amount': str(this)})
        allocated = amount - remaining
        return {
            'allocations': allocations, 'skipped': skipped, 'bills': described,
            'amount': str(amount), 'allocated': str(allocated), 'leftover': str(remaining),
        }


def vendor_position(company, supplier, currency=None):
    """
    Where the supplier stands, in one place (bill currency, which for a single-currency supplier
    is the payment currency): billed, paid, credited by debit notes, settled by advances, open,
    held by in-flight documents, credits available, and goods received but not yet billed.
    """
    from procurement.vendor_bill.models import VendorBill, BillStatus
    from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus
    from procurement.vendor_advance.models import VendorAdvance, VendorCreditKind
    from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService, LIVE_CREDIT_STATUSES
    from accounting.payment_management.utils.ap_settlement_service import APSettlementService

    bills = VendorBill.objects.filter(company=company, supplier=supplier, status=BillStatus.POSTED)
    if currency is not None:
        bills = bills.filter(currency=currency)
    bills = list(bills)
    reservations = APSettlementService.reservations([b.pk for b in bills])
    totals = {
        'bills': len(bills),
        'billed': sum((b.total_payable or _ZERO for b in bills), _ZERO),
        'paid': sum((b.settled_amount or _ZERO for b in bills), _ZERO),
        'credited': sum((b.credited_amount or _ZERO for b in bills), _ZERO),
        'adjusted': sum((b.advance_adjusted_amount or _ZERO for b in bills), _ZERO),
        'open': sum((b.open_amount for b in bills), _ZERO),
        'reserved': sum((r['amount'] for r in reservations.values()), _ZERO),
        'on_hold': sum((b.open_amount for b in bills if b.payment_hold), _ZERO),
        'open_bills': sum(1 for b in bills if b.open_amount > _ZERO),
    }
    oldest = min((b for b in bills if b.open_amount > _ZERO), key=fifo_key, default=None)
    totals['oldest_open_bill_date'] = oldest.supplier_invoice_date.isoformat() if oldest else None

    service = VendorAdvanceService()
    credits = VendorAdvance.objects.filter(company=company, supplier=supplier, status__in=LIVE_CREDIT_STATUSES)
    if currency is not None:
        credits = credits.filter(currency=currency)
    credits = list(credits)
    totals['advances_open'] = sum((c.balance for c in credits if c.kind == VendorCreditKind.ADVANCE), _ZERO)
    totals['ap_credits_open'] = sum((c.balance for c in credits if c.kind == VendorCreditKind.AP_CREDIT), _ZERO)
    totals['credits_available'] = sum((service.available(c) for c in credits), _ZERO)
    totals['net_payable'] = totals['open'] - totals['advances_open'] - totals['ap_credits_open']

    # Goods received, not yet billed — the same GR-IR formula as the AP aging report (base currency).
    received_not_billed = _ZERO
    for rec in PurchasePayableRecord.objects.filter(company=company, supplier=supplier).exclude(
            status=PayableStatus.REVERSED):
        open_part = ((rec.clearing_amount or _ZERO) - (rec.billed_amount or _ZERO)
                     + (rec.landed_cost_amount or _ZERO) - (rec.billed_landed_amount or _ZERO))
        if open_part > _ZERO:
            received_not_billed += open_part
    totals['received_not_billed'] = received_not_billed
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in totals.items()}
