"""
Accounts-Payable reporting (procurement side of the P2P → accounting integration).

Answers the recurring questions the operational two-stage GR-IR model makes hard to
see from the raw GL:

  * How much do we owe suppliers, and how old is it?          -> ap_aging()
  * How much has been received but not yet invoiced (GR-IR)?  -> gr_ir_reconciliation()
  * How much recoverable Input VAT is sitting in payables?    -> vat_report()
  * How much AIT have we withheld / must remit?               -> ait_report()

Design notes
------------
* All amounts are reported in company base currency using the ``*_base`` fields where
  the models store them; document-currency fields are labelled as such.
* Partial receipts need no special handling here: ``PurchasePayableLineItem`` and
  ``VendorBillLineItem`` already carry per-line VAT/AIT proportional to the received /
  billed quantity, so the reports simply aggregate those rows.
* Company scoping goes through ``UserAccessServiceUtils(request).get_scoped_company()``
  so the reports honour the ``?company=`` selector like the rest of the ERP.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date as date_cls
from decimal import Decimal

from django.utils import timezone

from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

_ZERO = Decimal('0')

# Standard aging buckets (upper bound in days; None = 90+)
AGING_BUCKETS = [
    ('current', 0),
    ('1_30', 30),
    ('31_60', 60),
    ('61_90', 90),
    ('90_plus', None),
]


def _bucket_for_age(days: int) -> str:
    if days <= 0:
        return 'current'
    if days <= 30:
        return '1_30'
    if days <= 60:
        return '31_60'
    if days <= 90:
        return '61_90'
    return '90_plus'


def _empty_buckets() -> dict:
    return {key: _ZERO for key, _ in AGING_BUCKETS}


def bill_open_base(bill) -> Decimal:
    """
    What a posted bill still owes, in base currency — the balance AP carries for it.

    Payments, debit notes and advance adjustments are recorded in the bill's currency and relieve
    AP at the bill's own rate (any difference to the rate of the day is booked as realized FX),
    so the open balance is the bill's base total less those reliefs converted at the bill rate.
    Subtracting them unconverted from the base total would mix currencies on foreign bills.
    """
    rate = bill.exchange_rate or Decimal('1')
    relieved = ((bill.settled_amount or _ZERO) + (bill.credited_amount or _ZERO)
                + (bill.advance_adjusted_amount or _ZERO))
    return ((bill.total_payable_base or _ZERO) - relieved * rate).quantize(Decimal('0.001'))


def _to_date(value) -> date_cls:
    if isinstance(value, date_cls):
        return value
    # Local day (Asia/Dhaka), not the UTC one: `timezone.now().date()` rolls over six
    # hours early and would drop documents dated today.
    return timezone.localdate()


class PayablesReportUtils:
    """Request-scoped payables reporting."""

    def __init__(self, request):
        self.request = request
        self.user_access = UserAccessServiceUtils(request)

    def _company(self):
        return self.user_access.get_scoped_company()

    # ── AP Aging ─────────────────────────────────────────────────────────────
    def ap_aging(self, as_of=None, supplier_id=None):
        """
        Two-part payables aging:
          * invoiced_ap  — real AP: bills in force at ``as_of`` with something still owed then,
                           aged by invoice date.
          * gr_ir        — goods received not yet invoiced at ``as_of``, aged by GRN receive date.
        Grouped per supplier, with grand totals and bucket totals. Both are rebuilt from dated
        documents (see ``as_of``), so a past date reports the position as it stood then.
        """
        from .as_of import bill_open_base_as_of, bill_relief_as_of, bills_in_force, gr_ir_open_as_of

        company = self._company()
        as_of = _to_date(as_of)

        suppliers = {}  # supplier_id -> aggregate dict

        def _row(sid, name):
            if sid not in suppliers:
                suppliers[sid] = {
                    'supplier_id': str(sid) if sid else None,
                    'supplier_name': name,
                    'invoiced_ap': _empty_buckets(),
                    'gr_ir': _empty_buckets(),
                    'invoiced_ap_total': _ZERO,
                    'gr_ir_total': _ZERO,
                }
            return suppliers[sid]

        # Rebuilt from dated documents, so a past "as at" date shows the position as it was then:
        # bills and GRNs that came later are left out, and so are payments, credits and billing
        # dated after it — while a bill paid in full or reversed since still shows (see as_of).
        # 1) Real AP — posted bills with something still owed at the date
        bills = bills_in_force(company, as_of, supplier_id)
        relief = bill_relief_as_of(bills, as_of)
        for bill in bills:
            open_amt = bill_open_base_as_of(bill, relief[bill.pk])
            if open_amt <= _ZERO:
                continue
            age = (as_of - _to_date(bill.supplier_invoice_date)).days
            row = _row(bill.supplier_id, getattr(bill.supplier, 'supplier_name', ''))
            row['invoiced_ap'][_bucket_for_age(age)] += open_amt
            row['invoiced_ap_total'] += open_amt

        # 2) GR-IR — received, not yet (fully) invoiced at the date
        for rec, gr_ir_open, receive_date in gr_ir_open_as_of(company, as_of, supplier_id):
            age = (as_of - _to_date(receive_date)).days
            row = _row(rec.supplier_id, getattr(rec.supplier, 'supplier_name', ''))
            row['gr_ir'][_bucket_for_age(age)] += gr_ir_open
            row['gr_ir_total'] += gr_ir_open

        rows = list(suppliers.values())
        rows.sort(key=lambda r: (r['supplier_name'] or '').lower())

        totals = {
            'invoiced_ap': _empty_buckets(),
            'gr_ir': _empty_buckets(),
            'invoiced_ap_total': _ZERO,
            'gr_ir_total': _ZERO,
        }
        for r in rows:
            for k, _ in AGING_BUCKETS:
                totals['invoiced_ap'][k] += r['invoiced_ap'][k]
                totals['gr_ir'][k] += r['gr_ir'][k]
            totals['invoiced_ap_total'] += r['invoiced_ap_total']
            totals['gr_ir_total'] += r['gr_ir_total']
        totals['grand_total'] = totals['invoiced_ap_total'] + totals['gr_ir_total']

        return {
            'as_of': as_of.isoformat(),
            'company': getattr(company, 'company_name', str(company)),
            'buckets': [k for k, _ in AGING_BUCKETS],
            'rows': rows,
            'totals': totals,
        }

    # ── GR-IR reconciliation ─────────────────────────────────────────────────
    def gr_ir_reconciliation(self, supplier_id=None):
        """
        Goods-received-not-invoiced control: per supplier + PO, the goods/landed value
        received vs billed, and the outstanding GR-IR balance still sitting in the
        clearing account. This is the key control for the two-stage model.
        """
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus

        company = self._company()
        qs = PurchasePayableRecord.objects.filter(
            company=company,
        ).exclude(status=PayableStatus.REVERSED).select_related('supplier', 'grn', 'purchase_order')
        if supplier_id:
            qs = qs.filter(supplier_id=supplier_id)

        rows = []
        totals = {'received': _ZERO, 'billed': _ZERO, 'outstanding': _ZERO}
        for rec in qs:
            received = (rec.clearing_amount or _ZERO) + (rec.landed_cost_amount or _ZERO)
            billed = (rec.billed_amount or _ZERO) + (rec.billed_landed_amount or _ZERO)
            outstanding = received - billed
            if received <= _ZERO and outstanding <= _ZERO:
                continue
            rows.append({
                'payable_id': str(rec.id),
                'supplier_id': str(rec.supplier_id),
                'supplier_name': getattr(rec.supplier, 'supplier_name', ''),
                'po_no': getattr(rec.purchase_order, 'po_no', ''),
                'grn_no': getattr(rec.grn, 'grn_no', ''),
                'received': received,
                'billed': billed,
                'outstanding': outstanding,
                'status': rec.status,
            })
            totals['received'] += received
            totals['billed'] += billed
            totals['outstanding'] += outstanding

        rows.sort(key=lambda r: (r['supplier_name'] or '').lower())
        return {
            'company': getattr(company, 'company_name', str(company)),
            'rows': rows,
            'totals': totals,
        }

    # ── VAT (recoverable input VAT) ──────────────────────────────────────────
    def vat_report(self, date_from=None, date_to=None, supplier_id=None):
        """Aggregate recoverable Input VAT from POSTED Vendor Bills, grouped by supplier."""
        return self._tax_report('vat_amount', date_from, date_to, supplier_id, label='vat')

    # ── AIT (withheld tax payable) ───────────────────────────────────────────
    def ait_report(self, date_from=None, date_to=None, supplier_id=None):
        """
        Aggregate withheld AIT payable from POSTED Vendor Bills grouped by supplier,
        plus any AIT withheld directly at payment time.
        """
        data = self._tax_report('ait_amount', date_from, date_to, supplier_id, label='ait')

        # Add AIT withheld at payment (Payment.withheld_ait) for completeness.
        from accounting.payment_management.models import Payment, PaymentStatus
        company = self._company()
        pay_qs = Payment.objects.filter(company=company, status=PaymentStatus.POSTED)
        if date_from:
            pay_qs = pay_qs.filter(created_at__date__gte=date_from)
        if date_to:
            pay_qs = pay_qs.filter(created_at__date__lte=date_to)
        if supplier_id:
            pay_qs = pay_qs.filter(supplier_id=supplier_id)
        payment_ait = _ZERO
        for p in pay_qs:
            payment_ait += (p.withheld_ait or _ZERO)
        data['payment_withheld_ait'] = payment_ait
        return data

    def _tax_report(self, field, date_from, date_to, supplier_id, label):
        from procurement.vendor_bill.models import VendorBill, VendorBillLineItem, BillStatus

        company = self._company()
        bill_qs = VendorBill.objects.filter(company=company, status=BillStatus.POSTED)
        if date_from:
            bill_qs = bill_qs.filter(supplier_invoice_date__gte=date_from)
        if date_to:
            bill_qs = bill_qs.filter(supplier_invoice_date__lte=date_to)
        if supplier_id:
            bill_qs = bill_qs.filter(supplier_id=supplier_id)

        bill_map = {b.id: b for b in bill_qs.select_related('supplier')}
        line_qs = VendorBillLineItem.objects.filter(vendor_bill_id__in=bill_map.keys())

        by_supplier = defaultdict(lambda: {'supplier_name': '', 'amount': _ZERO, 'bill_count': set()})
        grand = _ZERO
        for line in line_qs.values('vendor_bill_id', field):
            bill = bill_map.get(line['vendor_bill_id'])
            if not bill:
                continue
            amt = line[field] or _ZERO
            entry = by_supplier[bill.supplier_id]
            entry['supplier_name'] = getattr(bill.supplier, 'supplier_name', '')
            entry['amount'] += amt
            entry['bill_count'].add(bill.id)
            grand += amt

        rows = [
            {
                'supplier_id': str(sid),
                'supplier_name': v['supplier_name'],
                'amount': v['amount'],
                'bill_count': len(v['bill_count']),
            }
            for sid, v in by_supplier.items()
        ]
        rows.sort(key=lambda r: (r['supplier_name'] or '').lower())
        return {
            'company': getattr(company, 'company_name', str(company)),
            'tax_type': label.upper(),
            'date_from': date_from.isoformat() if isinstance(date_from, date_cls) else date_from,
            'date_to': date_to.isoformat() if isinstance(date_to, date_cls) else date_to,
            'rows': rows,
            'total': grand,
        }
