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
            payee_employee_id=payload.get('payee_employee') or None,
            related_purchase_order_id=payload.get('related_purchase_order') or None,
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
            advance_amount=Decimal(str(payload.get('advance_amount') or '0')),
            advance_purchase_order_id=payload.get('advance_purchase_order') or None,
            advance_project_id=payload.get('advance_project') or None,
            advance_over_cap_reason=payload.get('advance_over_cap_reason', '') or '',
            allocation_strategy=payload.get('allocation_strategy') or 'MANUAL',
            allocation_criteria=payload.get('allocation_criteria') or None,
            status=PaymentStatus.DRAFT,
            created_by=employee,
        )
        if not payment.currency_id:
            raise ValidationError("currency is required (bank account has no default currency).")
        if payment.payment_type == PaymentType.VENDOR and not payment.supplier_id:
            raise ValidationError("Vendor payments require a supplier.")
        self._apply_employee_payee(payment)
        payment.save()

        # Cheque payments: if no existing cheque was chosen but a cheque book was, create the
        # (DRAFT) issued cheque inline from the book's next available leaf and link it — so the
        # user never has to pre-create a Cheque in the cheque module. release() issues it later.
        if (payment.payment_method == PaymentMethod.CHEQUE
                and not payment.cheque_id and payload.get('cheque_book')):
            payment.cheque = self._create_issued_cheque(payment, payload)
            payment.save(update_fields=['cheque'])
        self._check_cheque(payment)

        self._write_allocations(payment, payload.get('allocations', []) or [])
        self._validate_allocations(payment)
        self._history(payment, PaymentStatus.DRAFT, PaymentStatus.DRAFT, "Created", employee)
        return payment

    @staticmethod
    def _apply_employee_payee(payment):
        """Resolve an EMPLOYEE payment's payee, party and default debit account.

        The party is resolved strictly: the employee purchase account carries a
        REQUIRED employee sub-ledger policy, so an unresolved party must stop the
        payment here rather than have the posting engine refuse the voucher after
        the cheque has been written.
        """
        from accounting.payment_management.models import PaymentType

        if payment.payment_type != PaymentType.EMPLOYEE:
            return
        if not payment.payee_employee_id:
            raise ValidationError("Employee payments require payee_employee.")
        if payment.supplier_id:
            raise ValidationError("An employee payment cannot also name a supplier.")

        employee = payment.payee_employee
        if employee.company_reference_id != payment.company.reference_id:
            raise ValidationError("The employee belongs to a different company.")

        from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
            get_employee_subsidiary,
        )
        payment.payee_subsidiary_entity = get_employee_subsidiary(payment.company, employee)
        if not (payment.payee_name or '').strip():
            payment.payee_name = employee.employee_full_name or ''

        po = payment.related_purchase_order
        if po is not None:
            if str(po.company_id) != str(payment.company_id):
                raise ValidationError(f"Purchase Order {po.po_no} belongs to a different company.")
            if not po.is_employee_settled:
                raise ValidationError(
                    f"Purchase Order {po.po_no} is settled with a supplier; pay its vendor bill instead.")

        if not payment.ap_account_id:
            # The running employee purchase balance is the default debit: an advance
            # and a reimbursement both move that account.
            from procurement.purchase_payable.models import ProcurementAccountingConfig
            proc = ProcurementAccountingConfig.objects.filter(company=payment.company).first()
            if proc is not None and proc.employee_purchase_account_id:
                payment.ap_account = proc.employee_purchase_account

    @staticmethod
    def _write_allocations(payment, rows):
        """Create the payment's allocations in the order given (that order is kept as ``sequence``)."""
        for seq, alloc in enumerate(rows, start=1):
            if alloc.get('purchase_payable') and not alloc.get('vendor_bill'):
                raise ValidationError(
                    "Pay the supplier's vendor bill, not the goods receipt: the bill carries what is "
                    "actually owed (after discounts, adjustments, VAT and AIT)."
                )
            if alloc.get('allocated_amount') in (None, ''):
                raise ValidationError("Each allocation needs an allocated_amount.")
            PaymentAllocation.objects.create(
                payment=payment,
                vendor_bill_id=alloc.get('vendor_bill'),
                target_content_type_id=alloc.get('target_content_type'),
                target_object_id=alloc.get('target_object_id', ''),
                allocated_amount=Decimal(str(alloc['allocated_amount'])),
                sequence=seq,
            )

    def _validate_allocations(self, payment):
        allocated = payment.allocated_total
        advance = payment.advance_amount or Decimal("0")
        if allocated + advance > payment.amount:
            raise ValidationError(
                f"Allocations ({allocated}) and advance ({advance}) exceed payment amount ({payment.amount}).")
        if payment.payment_type == PaymentType.VENDOR:
            if allocated <= 0 and advance <= 0:
                raise ValidationError(
                    "A vendor payment must pay at least one vendor bill or carry an advance.")
            # Every unit debits the supplier: bill allocations debit AP, the advance debits the
            # Supplier Advance account. Anything left over would sit in AP as an advance with no
            # document behind it, so the parts must add up to the amount exactly.
            if allocated + advance != payment.amount:
                raise ValidationError(
                    f"A vendor payment must be accounted for in full: {allocated} is allocated to vendor "
                    f"bills and {advance} is an advance, of {payment.amount}. Allocate or advance the "
                    f"remaining {payment.amount - allocated - advance}, or reduce the amount.")
        elif advance > 0:
            raise ValidationError("Only vendor payments can carry an advance.")
        self._ap.validate_bill_allocations(payment)
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        VendorAdvanceService().validate_payment_advance(payment)

    # ── edit (DRAFT only) ────────────────────────────────────────────────────
    _EDITABLE_FIELDS = {
        # payload key → (model attribute, cast)
        'supplier': ('supplier_id', None),
        'payee_employee': ('payee_employee_id', None),
        'related_purchase_order': ('related_purchase_order_id', None),
        'payee_name': ('payee_name', None),
        'ap_account': ('ap_account_id', None),
        'currency': ('currency_id', None),
        'fx_rate': ('fx_rate', Decimal),
        'withheld_ait': ('withheld_ait', Decimal),
        'ait_account': ('ait_account_id', None),
        'payment_date': ('payment_date', None),
        'cost_center': ('cost_center_id', None),
        'narration': ('narration', None),
        'amount': ('amount', Decimal),
        'advance_amount': ('advance_amount', Decimal),
        'advance_purchase_order': ('advance_purchase_order_id', None),
        'advance_project': ('advance_project_id', None),
        'advance_over_cap_reason': ('advance_over_cap_reason', None),
        'allocation_strategy': ('allocation_strategy', None),
        'allocation_criteria': ('allocation_criteria', None),
    }

    @transaction.atomic
    def update_payment(self, payment, payload: dict, employee=None) -> Payment:
        """
        Edit a DRAFT payment (a new one, or one a signatory sent back). Fields not in the payload
        keep their value; ``allocations``, when given, replaces the whole allocation set.

        The bank account and payment method cannot change once a cheque is attached — the cheque
        was written on that account's book. Cancel the draft and create a new payment instead.
        """
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if payment.status != PaymentStatus.DRAFT:
            raise ValidationError("Only DRAFT payments can be edited.")
        if payload.get('payment_type') and payload['payment_type'] != payment.payment_type:
            raise ValidationError("The payment type cannot be changed; create a new payment instead.")

        changed_bank = payload.get('bank_account') and str(payload['bank_account']) != str(payment.bank_account_id)
        changed_method = payload.get('payment_method') and payload['payment_method'] != payment.payment_method
        if payment.cheque_id and (changed_bank or changed_method):
            raise ValidationError(
                "This payment already has a cheque written on its bank account. Cancel it and create "
                "a new payment to change the bank account or payment method.")
        if changed_bank:
            bank_account = BankAccount.objects.get(pk=payload['bank_account'])
            if str(bank_account.company_id or bank_account.bank.company_id) != str(payment.company_id):
                raise ValidationError("The bank account belongs to a different company.")
            payment.bank_account = bank_account
        if changed_method:
            payment.payment_method = payload['payment_method']

        for key, (attr, cast) in self._EDITABLE_FIELDS.items():
            if key in payload:
                value = payload[key]
                if value in ('', None) and attr.endswith('_id'):
                    value = None
                elif value is None and attr in ('advance_over_cap_reason', 'narration', 'payee_name'):
                    value = ''
                elif cast is Decimal:
                    value = Decimal(str(value if value not in ('', None) else '0'))
                setattr(payment, attr, value)
        if payment.payment_type == PaymentType.VENDOR and not payment.supplier_id:
            raise ValidationError("Vendor payments require a supplier.")
        self._apply_employee_payee(payment)
        if not payment.currency_id:
            raise ValidationError("currency is required.")
        if payment.amount is None or payment.amount <= 0:
            raise ValidationError("amount must be greater than zero.")
        payment.save()

        if (payment.payment_method == PaymentMethod.CHEQUE
                and not payment.cheque_id and payload.get('cheque_book')):
            payment.cheque = self._create_issued_cheque(payment, payload)
            payment.save(update_fields=['cheque'])
        self._check_cheque(payment)

        if 'allocations' in payload:
            payment.allocations.all().delete()
            self._write_allocations(payment, payload.get('allocations') or [])
        self._validate_allocations(payment)
        self._history(payment, PaymentStatus.DRAFT, PaymentStatus.DRAFT, "Edited", employee)
        return payment

    @staticmethod
    def _check_cheque(payment):
        """
        The cheque pays the supplier the payment's NET amount (amount − AIT withheld); the AIT is
        paid to the tax authority, not to the supplier. A not-yet-issued cheque is kept in step
        (face value and payee); an issued one that disagrees is refused, because the bank will
        clear what is written on it while the voucher credits the bank with the net amount.
        """
        net = payment.net_amount
        if net <= Decimal("0"):
            raise ValidationError("Withheld AIT must be less than the payment amount.")
        # A cheque is written to the paisa; a net amount it cannot carry would clear at a rounded
        # figure that no longer matches the voucher's bank credit.
        if payment.payment_method == PaymentMethod.CHEQUE and net != net.quantize(Decimal("0.01")):
            raise ValidationError(
                f"A cheque carries at most 2 decimals, but this payment pays {net} net of AIT. "
                f"Adjust the amount or the AIT so the net amount is in whole paisa.")
        if not payment.cheque_id:
            return
        from accounting.cheque_management.models import Cheque, ChequeStatus
        cheque = Cheque.objects.select_for_update().filter(pk=payment.cheque_id).first()
        if not cheque:
            return
        if cheque.status == ChequeStatus.DRAFT:
            payee = payment.payee_name or (payment.supplier.supplier_name if payment.supplier_id else cheque.payee_name)
            if cheque.amount != net or cheque.payee_name != payee:
                cheque.amount = net
                cheque.payee_name = payee
                cheque.save(update_fields=['amount', 'payee_name'])
            return
        if cheque.amount != net:
            raise ValidationError(
                f"Cheque {cheque.cheque_number} is written for {cheque.amount}, but this payment pays "
                f"{net} ({payment.amount} less {payment.withheld_ait or 0} AIT withheld). "
                f"Use a cheque for {net}, or change the amount / AIT.")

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
            'amount': payment.net_amount,   # the supplier is paid net of AIT withheld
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

        If no active ERPSignatoryEngine is configured for Payment in this company — or no request
        context is available — fall back to the lightweight maker-checker (approve/reject below).
        On a resubmission after rejection, the existing chain is reset and re-notified.
        """
        from django.contrib.contenttypes.models import ContentType
        from django.utils.text import capfirst
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        content_type = ContentType.objects.get_for_model(payment)
        engine = ERPSignatoryEngine.objects.filter(
            company=payment.company, task_content_type=content_type,
            is_active=True, location__isnull=True).first()
        # A payment already under a chain restarts it even when its engine has been paused:
        # its old rows rule out maker-checker, so without a new round nobody could act on it.
        has_chain = self._has_signatory_chain(payment)
        if request is None or (engine is None and not has_chain):
            return  # no request context or no engine → maker-checker fallback

        if has_chain:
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
        self._check_cheque(payment)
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
            self._check_cheque(payment)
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
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        self._poster.post(payment)            # RELEASED -> POSTED + GL + cash txn
        self._ap.apply_payment(payment)       # settle vendor bills (and legacy receipt payables)
        VendorAdvanceService().create_from_payment(payment)   # the advance part, if any
        self._history(payment, PaymentStatus.RELEASED, PaymentStatus.POSTED, "Posted", employee)
        return payment

    @transaction.atomic
    def reverse(self, payment, reversal_date, reason="", employee=None):
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        VendorAdvanceService.reverse_for_payment(payment)   # refuses if the advance was used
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
