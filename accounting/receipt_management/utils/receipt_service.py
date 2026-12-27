"""
Receipt lifecycle service — DRAFT -> SUBMITTED -> APPROVED -> POSTED (-> REVERSED),
plus REJECTED / CANCELLED. Supports allocation + oldest-open-first auto-allocation.
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount

from accounting.receipt_management.models import (
    Receipt, ReceiptAllocation, ReceiptType, ReceiptStatus, ReceiptStatusHistory,
)
from accounting.receipt_management.utils.receipt_posting_service import ReceiptPostingService


class ReceiptService:

    def __init__(self):
        self._poster = ReceiptPostingService()

    def _history(self, receipt, frm, to, note, employee):
        ReceiptStatusHistory.objects.create(
            receipt=receipt, from_status=frm, to_status=to, action_note=note or "", acted_by=employee)

    @transaction.atomic
    def create_receipt(self, payload: dict, employee=None) -> Receipt:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        company = bank_account.company or bank_account.bank.company

        receipt = Receipt(
            company=company,
            receipt_type=payload['receipt_type'],
            payer_employee_id=payload.get('payer_employee') or None,
            payer_subsidiary_entity_id=payload.get('payer_subsidiary_entity'),
            payer_name=payload.get('payer_name', ''),
            bank_account=bank_account,
            ar_account_id=payload.get('ar_account'),
            receipt_method=payload.get('receipt_method', 'EFT'),
            incoming_cheque_id=payload.get('incoming_cheque'),
            amount=Decimal(str(payload['amount'])),
            currency_id=payload.get('currency') or bank_account.currency_id,
            fx_rate=Decimal(str(payload.get('fx_rate', '1'))),
            receipt_date=payload['receipt_date'],
            cost_center_id=payload.get('cost_center'),
            narration=payload.get('narration', ''),
            status=ReceiptStatus.DRAFT,
            created_by=employee,
        )
        if not receipt.currency_id:
            raise ValidationError("currency is required (bank account has no default currency).")
        receipt.save()

        for alloc in payload.get('allocations', []) or []:
            ReceiptAllocation.objects.create(
                receipt=receipt,
                target_content_type_id=alloc.get('target_content_type'),
                target_object_id=alloc.get('target_object_id', ''),
                reference=alloc.get('reference', ''),
                allocated_amount=Decimal(str(alloc['allocated_amount'])),
            )
        self._validate_allocations(receipt)
        self._history(receipt, ReceiptStatus.DRAFT, ReceiptStatus.DRAFT, "Created", employee)
        return receipt

    def _validate_allocations(self, receipt, at_posting=False):
        if receipt.allocated_total > receipt.amount:
            raise ValidationError(
                f"Allocations ({receipt.allocated_total}) exceed receipt amount ({receipt.amount}).")
        from accounting.receipt_management.utils.allocation_targets import check_open_amounts
        check_open_amounts(receipt)
        if receipt.receipt_type == ReceiptType.EMPLOYEE_REFUND:
            if not receipt.payer_employee_id:
                raise ValidationError(
                    "An employee refund needs the employee who is returning the money "
                    "(payer_employee).")
            if receipt.payer_employee.company_reference_id != receipt.company.reference_id:
                raise ValidationError("The employee belongs to a different company.")
            if not receipt.payer_subsidiary_entity_id:
                # The refund credits the employee's own sub-ledger, and that account
                # carries a REQUIRED policy, so the tag is resolved strictly here.
                from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
                    get_employee_subsidiary,
                )
                receipt.payer_subsidiary_entity = get_employee_subsidiary(
                    receipt.company, receipt.payer_employee)
                receipt.payer_name = (
                    receipt.payer_name or receipt.payer_employee.employee_full_name or '')
                receipt.save(update_fields=['payer_subsidiary_entity', 'payer_name'])
        if receipt.receipt_type == ReceiptType.SUPPLIER_REFUND:
            from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
            targets = VendorAdvanceService().validate_refund(receipt, at_posting=at_posting)
            if not receipt.payer_subsidiary_entity_id:
                # The refund credits the supplier's own sub-ledger: tag it with their entity.
                from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
                from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType
                supplier = targets[0][1].supplier
                receipt.payer_subsidiary_entity = ResolversAndValidators().resolve_subsidiary_entity(
                    company=receipt.company, entity_type=SubsidiaryEntityType.SUPPLIER, obj=supplier)
                receipt.payer_name = receipt.payer_name or supplier.supplier_name
                receipt.save(update_fields=['payer_subsidiary_entity', 'payer_name'])

    @transaction.atomic
    def add_allocation(self, receipt, payload, employee=None):
        if receipt.status not in (ReceiptStatus.DRAFT, ReceiptStatus.SUBMITTED):
            raise ValidationError("Allocations can only change before approval.")
        ReceiptAllocation.objects.create(
            receipt=receipt,
            target_content_type_id=payload.get('target_content_type'),
            target_object_id=payload.get('target_object_id', ''),
            reference=payload.get('reference', ''),
            allocated_amount=Decimal(str(payload['allocated_amount'])),
        )
        self._validate_allocations(receipt)
        return receipt

    # signatory chain (mirrors PaymentService): an engine for Receipt in the receipt's company drives
    # SUBMITTED -> APPROVED through ReceiptApprovalUtils; without one, maker-checker below.
    @staticmethod
    def _has_signatory_chain(receipt):
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        return ERPSignatoryApproval.objects.filter(
            task_content_type=ContentType.objects.get_for_model(receipt), task_object_id=str(receipt.pk)).exists()

    def _initialize_signatory_chain(self, receipt, request):
        from django.contrib.contenttypes.models import ContentType
        from django.utils.text import capfirst
        from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        content_type = ContentType.objects.get_for_model(receipt)
        engine = ERPSignatoryEngine.objects.filter(company=receipt.company, task_content_type=content_type,
                                                   is_active=True,
                                                   location__isnull=True).first()
        # A receipt already under a chain restarts it even when its engine has been paused:
        # its old rows rule out maker-checker, so without a new round nobody could act on it.
        has_chain = self._has_signatory_chain(receipt)
        if request is None or (engine is None and not has_chain):
            return  # maker-checker
        if has_chain:
            reset, message = ERPSignatoryApproval.reset_all_approvals(receipt)
            if not reset:
                raise ValidationError(message)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            ERPSignatoryApproval.notify_current_layer(
                receipt, f"Approval Required for {model_name}.", f"{model_name} requires approval.", model_name)
        else:
            ERPSignatoryApprovalUtils(request).create_approvals_for_task({
                'signatory_engine_id': engine.pk, 'task_object_id': receipt.pk, 'model_name': 'Receipt'})

    # transitions
    @transaction.atomic
    def submit(self, receipt, employee=None, request=None):
        if receipt.status != ReceiptStatus.DRAFT:
            raise ValidationError("Only DRAFT receipts can be submitted.")
        self._validate_allocations(receipt)
        receipt.status = ReceiptStatus.SUBMITTED
        receipt.submitted_by = employee
        receipt.save(update_fields=['status', 'submitted_by'])
        self._history(receipt, ReceiptStatus.DRAFT, ReceiptStatus.SUBMITTED, "Submitted", employee)
        self._initialize_signatory_chain(receipt, request)
        return receipt

    @transaction.atomic
    def approve(self, receipt, employee=None):
        if receipt.status != ReceiptStatus.SUBMITTED:
            raise ValidationError("Only SUBMITTED receipts can be approved.")
        if self._has_signatory_chain(receipt):
            raise ValidationError("This receipt is under signatory approval — approve it through the signatory workflow.")
        if employee and receipt.submitted_by_id and str(employee.pk) == str(receipt.submitted_by_id):
            raise ValidationError("Maker-checker violation: approver must differ from submitter.")
        receipt.status = ReceiptStatus.APPROVED
        receipt.approved_by = employee
        receipt.save(update_fields=['status', 'approved_by'])
        self._history(receipt, ReceiptStatus.SUBMITTED, ReceiptStatus.APPROVED, "Approved", employee)
        return receipt

    @transaction.atomic
    def reject(self, receipt, reason, employee=None):
        if receipt.status not in (ReceiptStatus.SUBMITTED, ReceiptStatus.APPROVED):
            raise ValidationError("Only SUBMITTED/APPROVED receipts can be rejected.")
        if receipt.status == ReceiptStatus.SUBMITTED and self._has_signatory_chain(receipt):
            raise ValidationError("This receipt is under signatory approval — reject it through the signatory workflow.")
        if not reason:
            raise ValidationError("rejection_reason is required.")
        frm = receipt.status
        receipt.status = ReceiptStatus.REJECTED
        receipt.rejection_reason = reason
        receipt.save(update_fields=['status', 'rejection_reason'])
        self._history(receipt, frm, ReceiptStatus.REJECTED, reason, employee)
        return receipt

    @transaction.atomic
    def post(self, receipt, employee=None):
        if receipt.receipt_type == ReceiptType.SUPPLIER_REFUND:
            self._validate_allocations(receipt, at_posting=True)
        self._poster.post(receipt)
        if receipt.receipt_type == ReceiptType.SUPPLIER_REFUND:
            from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
            VendorAdvanceService.apply_refund(receipt, +1)
        self._history(receipt, ReceiptStatus.APPROVED, ReceiptStatus.POSTED, "Posted", employee)
        return receipt

    @transaction.atomic
    def reverse(self, receipt, reversal_date, reason="", employee=None):
        from sales.receivables.utils.settlement_service import receipt_has_settlements
        if receipt_has_settlements(receipt):
            raise ValidationError(
                f"{receipt.receipt_no} is matched against sales invoices. Unallocate it under Collections first.")
        if receipt.receipt_type == ReceiptType.SUPPLIER_REFUND and receipt.status == ReceiptStatus.POSTED:
            from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
            VendorAdvanceService.apply_refund(receipt, -1)
        self._poster.reverse(receipt, reversal_date, reason)
        # Keep the cheque register honest (see PaymentService.reverse).
        if receipt.incoming_cheque_id:
            from accounting.cheque_management.utils.cheque_service import ChequeService
            ChequeService().sync_on_source_reversal(
                receipt.incoming_cheque, reason or f"Receipt {receipt.receipt_no} reversed")
        self._history(receipt, ReceiptStatus.POSTED, ReceiptStatus.REVERSED, reason or "Reversed", employee)
        return receipt

    @transaction.atomic
    def cancel(self, receipt, reason="", employee=None):
        if receipt.status not in (ReceiptStatus.DRAFT, ReceiptStatus.SUBMITTED, ReceiptStatus.APPROVED):
            raise ValidationError("Only DRAFT/SUBMITTED/APPROVED receipts can be cancelled.")
        frm = receipt.status
        receipt.status = ReceiptStatus.CANCELLED
        receipt.save(update_fields=['status'])
        self._history(receipt, frm, ReceiptStatus.CANCELLED, reason or "Cancelled", employee)
        return receipt
