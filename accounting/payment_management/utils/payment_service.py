"""
Payment lifecycle service — DRAFT -> SUBMITTED -> APPROVED -> RELEASED -> POSTED
(-> REVERSED), plus REJECTED / CANCELLED. Maker-checker: the maker creates +
submits; a different checker approves. GL posting + AP settlement run on POST.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount

from accounting.payment_management.models import (
    Payment, PaymentAllocation, PaymentStatus, PaymentType, PaymentMethod, PaymentStatusHistory,
)
from accounting.payment_management.utils.payment_posting_service import PaymentPostingService
from accounting.payment_management.utils.ap_settlement_service import APSettlementService


class PaymentService:

    def __init__(self):
        self._poster = PaymentPostingService()
        self._ap = APSettlementService()

    def _history(self, payment, frm, to, note, employee):
        PaymentStatusHistory.objects.create(
            payment=payment, from_status=frm, to_status=to, action_note=note or "", acted_by=employee)

    # ── create ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def create_payment(self, payload: dict, employee=None) -> Payment:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        company = bank_account.company or bank_account.bank.company

        payment = Payment(
            company=company,
            payment_type=payload['payment_type'],
            supplier_id=payload.get('supplier'),
            payee_name=payload.get('payee_name', ''),
            bank_account=bank_account,
            ap_account_id=payload.get('ap_account'),
            payment_method=payload.get('payment_method', 'EFT'),
            cheque_id=payload.get('cheque'),
            amount=Decimal(str(payload['amount'])),
            currency_id=payload.get('currency') or bank_account.currency_id,
            fx_rate=Decimal(str(payload.get('fx_rate', '1'))),
            withheld_ait=Decimal(str(payload.get('withheld_ait', '0'))),
            ait_account_id=payload.get('ait_account'),
            payment_date=payload['payment_date'],
            cost_center_id=payload.get('cost_center'),
            narration=payload.get('narration', ''),
            status=PaymentStatus.DRAFT,
            created_by=employee,
        )
        if not payment.currency_id:
            raise ValidationError("currency is required (bank account has no default currency).")
        if payment.payment_type == PaymentType.VENDOR and not payment.supplier_id:
            raise ValidationError("Vendor payments require a supplier.")
        payment.save()

        for alloc in payload.get('allocations', []) or []:
            PaymentAllocation.objects.create(
                payment=payment,
                purchase_payable_id=alloc.get('purchase_payable'),
                target_content_type_id=alloc.get('target_content_type'),
                target_object_id=alloc.get('target_object_id', ''),
                allocated_amount=Decimal(str(alloc['allocated_amount'])),
            )
        self._validate_allocations(payment)
        self._history(payment, PaymentStatus.DRAFT, PaymentStatus.DRAFT, "Created", employee)
        return payment

    def _validate_allocations(self, payment):
        allocated = payment.allocated_total
        if allocated > payment.amount:
            raise ValidationError(
                f"Allocations ({allocated}) exceed payment amount ({payment.amount}).")
        if payment.payment_type == PaymentType.VENDOR and allocated <= 0:
            raise ValidationError("Vendor payments require at least one allocation to a payable.")

    # ── transitions ──────────────────────────────────────────────────────────
    @transaction.atomic
    def submit(self, payment, employee=None):
        if payment.status != PaymentStatus.DRAFT:
            raise ValidationError("Only DRAFT payments can be submitted.")
        self._validate_allocations(payment)
        payment.status = PaymentStatus.SUBMITTED
        payment.submitted_by = employee
        payment.save(update_fields=['status', 'submitted_by'])
        self._history(payment, PaymentStatus.DRAFT, PaymentStatus.SUBMITTED, "Submitted", employee)
        return payment

    @transaction.atomic
    def approve(self, payment, employee=None):
        if payment.status != PaymentStatus.SUBMITTED:
            raise ValidationError("Only SUBMITTED payments can be approved.")
        # Maker-checker: approver must differ from the maker/submitter.
        if employee and payment.submitted_by_id and str(employee.pk) == str(payment.submitted_by_id):
            raise ValidationError("Maker-checker violation: approver must differ from submitter.")
        payment.status = PaymentStatus.APPROVED
        payment.approved_by = employee
        payment.save(update_fields=['status', 'approved_by'])
        self._history(payment, PaymentStatus.SUBMITTED, PaymentStatus.APPROVED, "Approved", employee)
        return payment

    @transaction.atomic
    def reject(self, payment, reason, employee=None):
        if payment.status not in (PaymentStatus.SUBMITTED, PaymentStatus.APPROVED):
            raise ValidationError("Only SUBMITTED/APPROVED payments can be rejected.")
        if not reason:
            raise ValidationError("rejection_reason is required.")
        frm = payment.status
        payment.status = PaymentStatus.REJECTED
        payment.rejection_reason = reason
        payment.save(update_fields=['status', 'rejection_reason'])
        self._history(payment, frm, PaymentStatus.REJECTED, reason, employee)
        return payment

    @transaction.atomic
    def release(self, payment, employee=None):
        if payment.status != PaymentStatus.APPROVED:
            raise ValidationError("Only APPROVED payments can be released.")
        # Cheque payment: issue the linked instrument (consume leaf, mark ISSUED).
        # The cheque posts no GL of its own — the payment's post() is its stage-1 entry.
        if payment.payment_method == PaymentMethod.CHEQUE and payment.cheque_id:
            from accounting.cheque_management.utils.cheque_service import ChequeService
            from accounting.cheque_management.models import Cheque, ChequeStatus
            cheque = Cheque.objects.get(pk=payment.cheque_id)
            if cheque.status == ChequeStatus.DRAFT:
                ChequeService().issue(cheque, user_name="payment release")
        payment.status = PaymentStatus.RELEASED
        payment.save(update_fields=['status'])
        self._history(payment, PaymentStatus.APPROVED, PaymentStatus.RELEASED, "Released", employee)
        return payment

    @transaction.atomic
    def post(self, payment, employee=None):
        self._poster.post(payment)            # RELEASED -> POSTED + GL + cash txn
        self._ap.apply_payment(payment)       # settle procurement payables
        self._history(payment, PaymentStatus.RELEASED, PaymentStatus.POSTED, "Posted", employee)
        return payment

    @transaction.atomic
    def reverse(self, payment, reversal_date, reason="", employee=None):
        self._ap.rollback_payment(payment)    # unwind settlement first
        self._poster.reverse(payment, reversal_date, reason)
        self._history(payment, PaymentStatus.POSTED, PaymentStatus.REVERSED, reason or "Reversed", employee)
        return payment

    @transaction.atomic
    def cancel(self, payment, reason="", employee=None):
        if payment.status not in (PaymentStatus.DRAFT, PaymentStatus.SUBMITTED, PaymentStatus.APPROVED):
            raise ValidationError("Only DRAFT/SUBMITTED/APPROVED payments can be cancelled.")
        frm = payment.status
        payment.status = PaymentStatus.CANCELLED
        payment.save(update_fields=['status'])
        self._history(payment, frm, PaymentStatus.CANCELLED, reason or "Cancelled", employee)
        return payment
