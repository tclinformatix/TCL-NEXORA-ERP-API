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

        # Cheque payments: if no existing cheque was chosen but a cheque book was, create the
        # (DRAFT) issued cheque inline from the book's next available leaf and link it — so the
        # user never has to pre-create a Cheque in the cheque module. release() issues it later.
        if (payment.payment_method == PaymentMethod.CHEQUE
                and not payment.cheque_id and payload.get('cheque_book')):
            payment.cheque = self._create_issued_cheque(payment, payload)
            payment.save(update_fields=['cheque'])

        for alloc in payload.get('allocations', []) or []:
            if alloc.get('purchase_payable') and not alloc.get('vendor_bill'):
                raise ValidationError(
                    "Pay the supplier's vendor bill, not the goods receipt: the bill carries what is "
                    "actually owed (after discounts, adjustments, VAT and AIT)."
                )
            PaymentAllocation.objects.create(
                payment=payment,
                vendor_bill_id=alloc.get('vendor_bill'),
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
            raise ValidationError("Vendor payments require at least one allocation to a vendor bill.")
        self._ap.validate_bill_allocations(payment)

    def _create_issued_cheque(self, payment, payload):
        """Create a DRAFT issued Cheque for a cheque payment from a chosen cheque book.

        Everything the Cheque needs is derived from the payment + treasury config, except the
        project (Cheque.project is required and there is no company-default project), which the
        caller supplies as `cheque_project`. `create_cheque` consumes the book's next available
        leaf and derives the cheque number from it.
        """
        from accounting.cheque_management.utils.cheque_service import ChequeService
        from accounting.cheque_management.models import ChequeDirection
        from accounting.bank_management.utils.config_resolver import (
            get_treasury_config, resolve_payment_journal, get_default_cost_center,
        )

        if not payload.get('cheque_project'):
            raise ValidationError("A project is required to write a cheque (cheque_project).")
        bank_gl = payment.bank_account.tagged_ledger_account
        if not bank_gl:
            raise ValidationError("Bank account has no tagged ledger account — configure it before paying by cheque.")

        config = get_treasury_config(payment.company)
        journal = resolve_payment_journal(config)
        cost_center = payment.cost_center or get_default_cost_center(payment.company, config)
        payee = payment.payee_name or (payment.supplier.supplier_name if payment.supplier_id else "")

        return ChequeService().create_cheque({
            'direction': ChequeDirection.ISSUED,
            'company': payment.company_id,
            'project': payload['cheque_project'],
            'cost_center': cost_center.id,
            'account': bank_gl.id,
            'journal_type': journal.id,
            'bank_account': payment.bank_account_id,
            'cheque_book': payload['cheque_book'],
            'cheque_number': payload.get('cheque_number'),  # auto from leaf when blank
            'amount': payment.amount,
            'cheque_date': payload.get('cheque_date') or payment.payment_date,
            'payee_name': payee,
        }, user=payment.created_by)

    # ── signatory approval wiring ──────────────────────────────────────────────
    def _has_signatory_chain(self, payment) -> bool:
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        content_type = ContentType.objects.get_for_model(payment)
        return ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(payment.pk)).exists()

    def _initialize_signatory_chain(self, payment, request):
        """Kick off the dynamic signatory approval chain (mirrors JournalEntryUtils.submit_journal).

        If no ERPSignatoryEngine is configured for Payment in this company — or no request
        context is available — fall back to the lightweight maker-checker (approve/reject below).
        On a resubmission after rejection, the existing chain is reset and re-notified.
        """
        from django.contrib.contenttypes.models import ContentType
        from django.utils.text import capfirst
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        content_type = ContentType.objects.get_for_model(payment)
        try:
            engine = ERPSignatoryEngine.objects.get(
                company=payment.company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            return  # no engine → maker-checker fallback
        if request is None:
            return  # engine drive needs request context; leave for maker-checker

        if ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(payment.pk)).exists():
            reset, message = ERPSignatoryApproval.reset_all_approvals(payment)
            if not reset:
                raise ValidationError(message)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            ERPSignatoryApproval.notify_current_layer(
                payment, f"Approval Required for {model_name}.",
                f"{model_name} requires approval.", model_name)
        else:
            ERPSignatoryApprovalUtils(request).create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': payment.pk,
                'model_name': 'Payment',
            })

    # ── transitions ──────────────────────────────────────────────────────────
    @transaction.atomic
    def submit(self, payment, employee=None, request=None):
        if payment.status != PaymentStatus.DRAFT:
            raise ValidationError("Only DRAFT payments can be submitted.")
        self._validate_allocations(payment)
        payment.status = PaymentStatus.SUBMITTED
        payment.submitted_by = employee
        payment.save(update_fields=['status', 'submitted_by'])
        self._history(payment, PaymentStatus.DRAFT, PaymentStatus.SUBMITTED, "Submitted", employee)
        self._initialize_signatory_chain(payment, request)
        return payment

    @transaction.atomic
    def approve(self, payment, employee=None):
        if payment.status != PaymentStatus.SUBMITTED:
            raise ValidationError("Only SUBMITTED payments can be approved.")
        # When a dynamic signatory chain exists, approval is driven by the signatory engine
        # (the SignatoryCard hits the generic /signatory-layer-approval/ endpoints), which
        # advances the payment via PaymentApprovalUtils.post_approval_logic.
        if self._has_signatory_chain(payment):
            raise ValidationError(
                "This payment is under signatory approval — approve it through the signatory workflow.")
        # Maker-checker fallback (companies with no signatory engine for Payment).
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
        if self._has_signatory_chain(payment):
            raise ValidationError(
                "This payment is under signatory approval — reject it through the signatory workflow.")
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
        self._ap.apply_payment(payment)       # settle vendor bills (and legacy receipt payables)
        self._history(payment, PaymentStatus.RELEASED, PaymentStatus.POSTED, "Posted", employee)
        return payment

    @transaction.atomic
    def reverse(self, payment, reversal_date, reason="", employee=None):
        self._ap.rollback_payment(payment)    # unwind settlement first
        self._poster.reverse(payment, reversal_date, reason)
        # Keep the cheque register honest: without this a cheque-backed payment leaves its cheque
        # reading CLEARED against a REVERSED payment.
        if payment.cheque_id:
            from accounting.cheque_management.utils.cheque_service import ChequeService
            ChequeService().sync_on_source_reversal(
                payment.cheque, reason or f"Payment {payment.payment_no} reversed")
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
