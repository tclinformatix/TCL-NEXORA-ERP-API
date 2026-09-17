"""
AP settlement — keeps procurement's settlement figures in lockstep with posted/reversed payments.

A supplier payment settles **vendor bills**. The bill's voucher credited supplier AP with what
is owed (goods − discount ± PO adjustments + VAT − AIT withheld on the bill), and the payment's
voucher debits that same AP account, so the bill is the only document whose open amount matches
the ledger. The GRN clearing record (PurchasePayableRecord) is the GR-IR accrual: it follows its
bills' payment progress for status only.

Allocations made before this (``purchase_payable`` set, ``vendor_bill`` empty) still settle the
way they always did, so payments already in the approval pipeline at deploy post unchanged.

AIT is withheld once: on the bill (Cr AIT payable when the bill posts) or on the payment
(``withheld_ait``), never both for the same bill.
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus

_ZERO = Decimal("0")


class APSettlementService:

    # ── validation (create / submit / post) ─────────────────────────────────────

    def validate_bill_allocations(self, payment):
        from procurement.vendor_bill.models import BillStatus
        for alloc in payment.allocations.select_related('vendor_bill__currency'):
            bill = alloc.vendor_bill
            if bill is None:
                continue
            if bill.status != BillStatus.POSTED:
                raise ValidationError(
                    f"Vendor bill {bill.bill_no} is {bill.get_status_display()}; only a posted bill can be paid.")
            if payment.supplier_id and str(bill.supplier_id) != str(payment.supplier_id):
                raise ValidationError(f"Vendor bill {bill.bill_no} belongs to a different supplier.")
            if bill.currency_id and payment.currency_id and bill.currency_id != payment.currency_id:
                raise ValidationError(
                    f"Vendor bill {bill.bill_no} is in {getattr(bill.currency, 'code', 'another currency')}; "
                    f"pay it in the same currency.")
            if alloc.allocated_amount > bill.open_amount:
                raise ValidationError(
                    f"Allocation {alloc.allocated_amount} exceeds the open amount {bill.open_amount} "
                    f"of vendor bill {bill.bill_no}.")
            if (payment.withheld_ait or _ZERO) > _ZERO and (bill.ait_amount or _ZERO) > _ZERO:
                raise ValidationError(
                    f"AIT of {bill.ait_amount} was already withheld on vendor bill {bill.bill_no}; "
                    f"do not withhold it again on the payment.")

    # ── bills ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _sync_payables_from_bill(bill):
        """A receipt is paid when every posted bill covering it is paid (status only)."""
        from procurement.vendor_bill.models import BillStatus, BillPaymentStatus
        for payable in bill.payable_records.select_for_update():
            if payable.status not in (PayableStatus.BILLED, PayableStatus.PARTIALLY_PAID, PayableStatus.FULLY_PAID):
                continue    # still being billed, or reversed: billing owns the status
            bills = list(payable.vendor_bills.filter(status=BillStatus.POSTED))
            if bills and all(b.payment_status == BillPaymentStatus.FULLY_PAID for b in bills):
                status = PayableStatus.FULLY_PAID
            elif any((b.settled_amount or _ZERO) > _ZERO for b in bills) or (payable.settled_amount or _ZERO) > _ZERO:
                status = PayableStatus.PARTIALLY_PAID
            else:
                status = PayableStatus.BILLED
            if payable.status != status:
                payable.status = status
                payable.save(update_fields=['status'])

    def _settle_bill(self, alloc, sign):
        from procurement.vendor_bill.models import VendorBill
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        bill = VendorBill.objects.select_for_update().get(pk=alloc.vendor_bill_id)
        if sign > 0 and alloc.allocated_amount > bill.open_amount:
            raise ValidationError(
                f"Allocation {alloc.allocated_amount} exceeds the open amount {bill.open_amount} "
                f"of vendor bill {bill.bill_no}.")
        bill.settled_amount = max(_ZERO, (bill.settled_amount or _ZERO) + sign * alloc.allocated_amount)
        bill.save(update_fields=['settled_amount'])
        VendorBillService.refresh_payment_status(bill)
        self._sync_payables_from_bill(bill)

    # ── legacy receipt-payable allocations ─────────────────────────────────────

    def _recompute_status(self, payable: PurchasePayableRecord):
        settled = payable.settled_amount or _ZERO
        total = payable.total_amount or _ZERO
        if settled <= 0:
            payable.status = PayableStatus.BILLED
        elif settled >= total:
            payable.status = PayableStatus.FULLY_PAID
        else:
            payable.status = PayableStatus.PARTIALLY_PAID

    def _sync_vendor_bills(self, payable: PurchasePayableRecord):
        """Legacy: a bill's settlement = its payables' legacy settlement + direct bill payments."""
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        from accounting.payment_management.models import PaymentStatus
        for bill in payable.vendor_bills.all():
            payables = list(bill.payable_records.all())
            total = sum((p.total_amount or _ZERO) for p in payables)
            legacy = sum((p.settled_amount or _ZERO) for p in payables)
            direct = sum(
                (a.allocated_amount for a in bill.payment_allocations.filter(payment__status=PaymentStatus.POSTED)),
                _ZERO,
            )
            settled = (min(legacy, total) if total else legacy) + direct
            bill.settled_amount = min(settled, bill.total_payable or settled)
            bill.save(update_fields=['settled_amount'])
            VendorBillService.refresh_payment_status(bill)

    def _settle_payable(self, alloc, sign):
        payable = PurchasePayableRecord.objects.select_for_update().get(pk=alloc.purchase_payable_id)
        if sign > 0:
            remaining = (payable.total_amount or _ZERO) - (payable.settled_amount or _ZERO)
            if alloc.allocated_amount > remaining:
                raise ValidationError(
                    f"Allocation {alloc.allocated_amount} exceeds remaining payable {remaining} on {payable}.")
        payable.settled_amount = max(_ZERO, (payable.settled_amount or _ZERO) + sign * alloc.allocated_amount)
        self._recompute_status(payable)
        payable.save(update_fields=['settled_amount', 'status'])
        self._sync_vendor_bills(payable)

    # ── entry points ────────────────────────────────────────────────────────────

    @transaction.atomic
    def apply_payment(self, payment):
        """On POST: settle each allocation's bill (or legacy receipt payable)."""
        self.validate_bill_allocations(payment)
        for alloc in payment.allocations.all():
            if alloc.vendor_bill_id:
                self._settle_bill(alloc, +1)
            elif alloc.purchase_payable_id:
                self._settle_payable(alloc, +1)

    @transaction.atomic
    def rollback_payment(self, payment):
        """On REVERSE: take each allocation back off its bill (or legacy receipt payable)."""
        for alloc in payment.allocations.all():
            if alloc.vendor_bill_id:
                self._settle_bill(alloc, -1)
            elif alloc.purchase_payable_id:
                self._settle_payable(alloc, -1)
