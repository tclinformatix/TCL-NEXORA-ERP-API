"""
Vendor credits (advances + AP credits): creation, scope, availability and the PO advance cap.

Creation paths
  * ``create_from_payment``      an advance payment posted (Dr Supplier Advance / Cr Bank).
  * ``sync_bill_excess_credit``  payments + debit notes + adjustments on a bill went past what it
                                 owed; the excess is a debit sitting in AP → an AP_CREDIT, kept equal
                                 to the bill's excess every time the bill's coverage changes.
  * backfill / opening import    see the ``backfill_vendor_credits`` management command.

Availability = balance − what in-flight documents (draft/submitted/approved adjustments, and
supplier-refund receipts not yet posted) already hold against the credit.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum

from procurement.vendor_advance.models import (
    VendorAdvance, VendorCreditKind, VendorCreditSource, VendorCreditStatus,
    VendorAdjustmentLine, IN_FLIGHT_ADJUSTMENT_STATUSES,
)

_ZERO = Decimal('0')
LIVE_CREDIT_STATUSES = (VendorCreditStatus.OPEN, VendorCreditStatus.PARTIAL)


# ── scope ──────────────────────────────────────────────────────────────────────

def bill_projects(bill):
    """Every project a bill's goods were received for (GRN warehouse, else requisition)."""
    projects = set()
    for line in bill.line_items.select_related(
        'grn_line__grn__warehouse', 'po_line__tagged_requisition_line__requisition',
    ):
        warehouse = getattr(getattr(line.grn_line, 'grn', None), 'warehouse', None)
        if warehouse is not None and warehouse.project_id:
            projects.add(str(warehouse.project_id))
        requisition = getattr(getattr(line.po_line, 'tagged_requisition_line', None), 'requisition', None)
        if requisition is not None and requisition.project_id:
            projects.add(str(requisition.project_id))
    try:
        raised = bill.purchase_order.requisition
        if raised and raised.requisition_no_id and raised.requisition_no.project_id:
            projects.add(str(raised.requisition_no.project_id))
    except Exception:  # noqa: BLE001 — a PO without a raise chain simply has no project here
        pass
    return projects


def project_cost_center(project):
    """The cost center raised for a project, if one exists."""
    if not project:
        return None
    from cost_center.models import CostCenter
    return CostCenter.objects.filter(cost_center_project=project).order_by('id').first()


def credit_fits_bill(credit, bill, projects=None):
    """Why ``credit`` cannot be used on ``bill`` (a message), or None when it can."""
    if str(credit.supplier_id) != str(bill.supplier_id):
        return f"{credit.advance_no} belongs to a different supplier than bill {bill.bill_no}."
    if str(credit.company_id) != str(bill.company_id):
        return f"{credit.advance_no} belongs to a different company than bill {bill.bill_no}."
    if credit.currency_id and bill.currency_id and credit.currency_id != bill.currency_id:
        return f"{credit.advance_no} is in a different currency than bill {bill.bill_no}."
    if credit.purchase_order_id and str(credit.purchase_order_id) != str(bill.purchase_order_id):
        return (f"{credit.advance_no} was paid against PO {credit.purchase_order.po_no}; "
                f"bill {bill.bill_no} is for another PO.")
    if credit.project_id:
        projects = projects if projects is not None else bill_projects(bill)
        if str(credit.project_id) not in projects:
            return f"{credit.advance_no} is tied to project {credit.project_id}; bill {bill.bill_no} is not for it."
    return None


class VendorAdvanceService:

    # ── availability ─────────────────────────────────────────────────────────

    @staticmethod
    def credit_reservations(credit_ids, exclude_adjustment_id=None, exclude_receipt_id=None):
        """{credit_id: {'amount', 'documents'}} held by in-flight adjustments and refund receipts."""
        out = {}

        def add(credit_id, amount, doc_no):
            row = out.setdefault(str(credit_id), {'amount': _ZERO, 'documents': []})
            row['amount'] += amount or _ZERO
            if doc_no and doc_no not in row['documents']:
                row['documents'].append(doc_no)

        lines = VendorAdjustmentLine.objects.filter(
            advance_id__in=list(credit_ids), adjustment__status__in=IN_FLIGHT_ADJUSTMENT_STATUSES,
        )
        if exclude_adjustment_id:
            lines = lines.exclude(adjustment_id=exclude_adjustment_id)
        for credit_id, amount, doc_no in lines.values_list('advance_id', 'amount', 'adjustment__adjustment_no'):
            add(credit_id, amount, doc_no)

        from django.contrib.contenttypes.models import ContentType
        from accounting.receipt_management.models import ReceiptAllocation, ReceiptStatus
        ct = ContentType.objects.get_for_model(VendorAdvance)
        allocs = ReceiptAllocation.objects.filter(
            target_content_type=ct, target_object_id__in=[str(c) for c in credit_ids],
            receipt__status__in=(ReceiptStatus.DRAFT, ReceiptStatus.SUBMITTED, ReceiptStatus.APPROVED),
        )
        if exclude_receipt_id:
            allocs = allocs.exclude(receipt_id=exclude_receipt_id)
        for credit_id, amount, doc_no in allocs.values_list('target_object_id', 'allocated_amount',
                                                            'receipt__receipt_no'):
            add(credit_id, amount, doc_no)
        return out

    def available(self, credit, exclude_adjustment_id=None, exclude_receipt_id=None):
        reserved = self.credit_reservations(
            [credit.pk], exclude_adjustment_id, exclude_receipt_id).get(str(credit.pk), {}).get('amount', _ZERO)
        return max(_ZERO, credit.balance - reserved)

    @staticmethod
    def open_credits(company, supplier, currency=None):
        qs = VendorAdvance.objects.filter(company=company, supplier=supplier, status__in=LIVE_CREDIT_STATUSES)
        if currency is not None:
            qs = qs.filter(currency=currency)
        return qs.select_related('purchase_order', 'project', 'currency')

    # ── PO advance cap ────────────────────────────────────────────────────────

    @staticmethod
    def po_unbilled_value(po, exclude_payment_id=None):
        """
        PO value the supplier has not billed yet and no advance already covers:
        grand total − posted bills − open advances on the PO − advances in in-flight payments.
        """
        from procurement.vendor_bill.models import VendorBill, BillStatus
        from accounting.payment_management.models import Payment, IN_FLIGHT_PAYMENT_STATUSES
        billed = VendorBill.objects.filter(
            purchase_order=po, supplier_id=po.supplier_id, status=BillStatus.POSTED,
        ).aggregate(s=Sum('total_payable'))['s'] or _ZERO
        open_advances = sum(
            (a.balance for a in VendorAdvance.objects.filter(
                purchase_order=po, kind=VendorCreditKind.ADVANCE, status__in=LIVE_CREDIT_STATUSES)),
            _ZERO,
        )
        pending = Payment.objects.filter(advance_purchase_order=po, status__in=IN_FLIGHT_PAYMENT_STATUSES)
        if exclude_payment_id:
            pending = pending.exclude(pk=exclude_payment_id)
        pending = pending.aggregate(s=Sum('advance_amount'))['s'] or _ZERO
        return (po.grand_total or _ZERO) - billed - open_advances - pending

    def validate_payment_advance(self, payment):
        """Advance-part rules for a vendor payment (create / edit / submit)."""
        advance = payment.advance_amount or _ZERO
        if advance < _ZERO:
            raise ValidationError("advance_amount cannot be negative.")
        if advance == _ZERO:
            return
        from accounting.payment_management.models import PaymentType
        if payment.payment_type != PaymentType.VENDOR:
            raise ValidationError("Only vendor payments can carry an advance.")
        if (payment.withheld_ait or _ZERO) > _ZERO and payment.allocations.exists():
            raise ValidationError(
                "AIT withheld on a payment that both pays bills and advances money cannot be split "
                "between them. Pay the advance as its own payment.")
        po = payment.advance_purchase_order
        if po is not None:
            if po.is_employee_settled:
                raise ValidationError(
                    f"PO {po.po_no} is paid in cash by an employee, so there is no supplier to "
                    "advance money to. Advance the employee with an EMPLOYEE payment instead.")
            if po.supplier_id and str(po.supplier_id) != str(payment.supplier_id):
                raise ValidationError(f"PO {po.po_no} is with a different supplier.")
            if str(po.company_id) != str(payment.company_id):
                raise ValidationError(f"PO {po.po_no} belongs to a different company.")
            headroom = self.po_unbilled_value(po, exclude_payment_id=payment.pk)
            if advance > headroom and not (payment.advance_over_cap_reason or '').strip():
                raise ValidationError(
                    f"The advance of {advance} is more than PO {po.po_no}'s value not yet billed or "
                    f"advanced ({max(_ZERO, headroom)}). Give a reason (advance_over_cap_reason) to continue.")

    # ── payment-linked advances ──────────────────────────────────────────────

    def create_from_payment(self, payment):
        """A posted payment's advance part becomes an open VendorAdvance."""
        advance = payment.advance_amount or _ZERO
        if advance <= _ZERO:
            return None
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        config = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
        cost_center = project_cost_center(payment.advance_project) or payment.cost_center
        has_bills = payment.allocations.exists()
        return VendorAdvance.objects.create(
            company=payment.company, supplier=payment.supplier,
            kind=VendorCreditKind.ADVANCE, source=VendorCreditSource.PAYMENT, source_payment=payment,
            purchase_order=payment.advance_purchase_order, project=payment.advance_project,
            cost_center=cost_center, currency=payment.currency, fx_rate=payment.fx_rate or Decimal('1'),
            advance_date=payment.payment_date, amount=advance,
            ait_withheld=_ZERO if has_bills else (payment.withheld_ait or _ZERO),
            ledger_account=config.supplier_advance_account if config else None,
            over_cap_reason=payment.advance_over_cap_reason or '',
            created_by=payment.created_by,
        )

    @staticmethod
    def reverse_for_payment(payment):
        """Reversing a payment takes its advance back — unless part of it was already used."""
        for credit in VendorAdvance.objects.select_for_update().filter(
            source_payment=payment, source=VendorCreditSource.PAYMENT,
        ).exclude(status__in=(VendorCreditStatus.REVERSED, VendorCreditStatus.VOID)):
            if (credit.adjusted_amount or _ZERO) > _ZERO or (credit.refunded_amount or _ZERO) > _ZERO:
                raise ValidationError(
                    f"Advance {credit.advance_no} from this payment has already been used "
                    f"({credit.adjusted_amount} adjusted, {credit.refunded_amount} refunded). "
                    f"Reverse those documents first.")
            if VendorAdjustmentLine.objects.filter(
                    advance=credit, adjustment__status__in=IN_FLIGHT_ADJUSTMENT_STATUSES).exists():
                raise ValidationError(
                    f"Advance {credit.advance_no} is named in a Vendor Adjustment awaiting posting. "
                    f"Cancel it first.")
            credit.status = VendorCreditStatus.REVERSED
            credit.save(update_fields=['status'])

    # ── supplier refunds (Receipt type SUPPLIER_REFUND) ──────────────────────

    @staticmethod
    def refund_targets(receipt):
        """[(allocation, credit)] for a supplier-refund receipt; every allocation must name a credit."""
        from django.contrib.contenttypes.models import ContentType
        ct = ContentType.objects.get_for_model(VendorAdvance)
        out = []
        for alloc in receipt.allocations.all():
            if alloc.target_content_type_id != ct.pk or not alloc.target_object_id:
                raise ValidationError("A supplier refund must be allocated to the vendor advances / credits it returns.")
            credit = VendorAdvance.objects.filter(pk=alloc.target_object_id).first()
            if credit is None:
                raise ValidationError(f"Vendor credit {alloc.target_object_id} not found.")
            out.append((alloc, credit))
        return out

    def validate_refund(self, receipt, at_posting=False):
        targets = self.refund_targets(receipt)
        if not targets:
            raise ValidationError("A supplier refund must name the vendor advance(s) / credit(s) it returns.")
        total = sum((a.allocated_amount for a, _ in targets), _ZERO)
        if total != receipt.amount:
            raise ValidationError(f"A supplier refund must be allocated in full ({total} of {receipt.amount}).")
        suppliers = {str(c.supplier_id) for _, c in targets}
        if len(suppliers) != 1:
            raise ValidationError("A supplier refund can only return credits of one supplier.")
        per_credit, credits = {}, {}
        for alloc, credit in targets:
            if str(credit.company_id) != str(receipt.company_id):
                raise ValidationError(f"{credit.advance_no} belongs to a different company.")
            if credit.currency_id != receipt.currency_id:
                raise ValidationError(f"{credit.advance_no} is in a different currency than this receipt.")
            if credit.status not in LIVE_CREDIT_STATUSES:
                raise ValidationError(f"{credit.advance_no} is {credit.get_status_display()} and cannot be refunded.")
            credits[str(credit.pk)] = credit
            per_credit[str(credit.pk)] = per_credit.get(str(credit.pk), _ZERO) + alloc.allocated_amount
        for credit_id, amount in per_credit.items():
            credit = credits[credit_id]
            limit = credit.balance if at_posting else self.available(credit, exclude_receipt_id=receipt.pk)
            if amount > limit:
                raise ValidationError(f"{credit.advance_no} has {limit} available to refund; this receipt returns {amount}.")
        return targets

    @staticmethod
    def apply_refund(receipt, sign):
        """Posting (+1) / reversal (−1) of a supplier refund moves each credit's refunded amount."""
        targets = VendorAdvanceService.refund_targets(receipt)
        for alloc, credit in sorted(targets, key=lambda t: str(t[1].pk)):
            credit = VendorAdvance.objects.select_for_update().get(pk=credit.pk)
            credit.refunded_amount = max(_ZERO, (credit.refunded_amount or _ZERO) + sign * alloc.allocated_amount)
            credit.save(update_fields=['refunded_amount'])
            credit.refresh_status()

    # ── AP credit from over-coverage ─────────────────────────────────────────

    @staticmethod
    def sync_bill_excess_credit(bill):
        """
        Keep the bill's AP_CREDIT equal to how far payments, debit notes and adjustments went past
        what it owed. The GL already holds that amount as a debit in supplier AP; this only makes
        it visible and usable. Refuses a change that would take back credit already used.
        """
        from procurement.vendor_bill.models import VendorBill
        bill = VendorBill.objects.get(pk=bill.pk)
        excess = bill.excess_amount
        credit = VendorAdvance.objects.select_for_update().filter(
            source_bill=bill, source=VendorCreditSource.DEBIT_NOTE_EXCESS,
        ).exclude(status=VendorCreditStatus.REVERSED).first()
        if credit is None:
            if excess <= _ZERO:
                return None
            from accounting.payment_management.utils.payment_posting_service import PaymentPostingService
            return VendorAdvance.objects.create(
                company=bill.company, supplier=bill.supplier,
                kind=VendorCreditKind.AP_CREDIT, source=VendorCreditSource.DEBIT_NOTE_EXCESS,
                source_bill=bill, source_key=f"BILL-EXCESS:{bill.pk}",
                purchase_order=None, project=None,
                cost_center=PaymentPostingService.bill_ap_cost_center(bill),
                currency=bill.currency or _base_currency(bill.company), fx_rate=bill.exchange_rate or Decimal('1'),
                advance_date=bill.supplier_invoice_date, amount=excess,
                ledger_account=bill.ap_account,
                remarks=f"Debit notes and payments on {bill.bill_no} went past what it owed.",
            )
        used = (credit.adjusted_amount or _ZERO) + (credit.refunded_amount or _ZERO)
        if excess < used:
            raise ValidationError(
                f"Supplier credit {credit.advance_no} from bill {bill.bill_no} has already been used "
                f"({used}); this change would leave it at {excess}. Reverse the adjustment or refund "
                f"that used it first.")
        if excess == credit.amount:
            return credit
        credit.amount = excess
        if excess == _ZERO:
            credit.status = VendorCreditStatus.VOID
            credit.save(update_fields=['amount', 'status'])
        else:
            if credit.status == VendorCreditStatus.VOID:
                credit.status = VendorCreditStatus.OPEN
            credit.save(update_fields=['amount', 'status'])
            credit.refresh_status()
        return credit


def _base_currency(company):
    from accounting.models import CompanyAccountingConfig
    cfg = CompanyAccountingConfig.objects.filter(company=company).select_related('currency').first()
    if cfg is None or not cfg.currency_id:
        raise ValidationError('Could not determine base currency from accounting config.')
    return cfg.currency
