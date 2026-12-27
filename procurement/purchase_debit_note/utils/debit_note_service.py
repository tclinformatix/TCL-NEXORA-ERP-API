"""
Debit Note Service
==================
Creates supplier Debit Notes from QC rejection and runs the posting cascade on
Debit Note approval (signatory-driven, mirrors GRNApprovalService).

  create_for_qc_returns()  → one DRAFT Debit Note covering all REJECT_RETURN lines
  submit_for_approval()    → DRAFT → PENDING_APPROVAL (ERPSignatoryApproval)
  post_approval_logic()    → withdraw stock + post journal + reduce payable → POSTED
  post_rejection_logic()   → REJECTED
  get_main_status()        → current status for the signatory layer
"""

import logging
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus
from inventory_management.quality_control.utils.qc_stock_service import QCStockDispositionService
from procurement.purchase_debit_note.models import (
    ProcurementDebitNote, ProcurementDebitNoteLineItem,
    DebitNoteStatus, DebitNoteReasonType,
)
from procurement.purchase_debit_note.utils.debit_note_journal_service import (
    DebitNoteJournalPostingService,
)
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

_THREE = Decimal('0.001')
_ZERO = Decimal('0')

NOTIFICATION_LINK_DICT = {
    'Procurement Debit Note': 'inventory-management/debit-note/{id}?company_id={company_id}',
}


class DebitNoteService:

    def __init__(self):
        self._stock_service = QCStockDispositionService()
        self._journal_service = DebitNoteJournalPostingService()

    # ── Creation from QC returns ──────────────────────────────────────────────

    def create_for_qc_returns(self, qc, return_lines, employee):
        """Convenience wrapper — REJECT_RETURN lines → RETURN debit note."""
        return self.create_for_qc_lines(qc, return_lines, DebitNoteReasonType.RETURN, employee)

    def create_for_qc_scrap(self, qc, scrap_lines, employee):
        """Convenience wrapper — REJECT_SCRAP lines → SCRAP debit note (write-off)."""
        return self.create_for_qc_lines(qc, scrap_lines, DebitNoteReasonType.SCRAP, employee)

    def create_for_qc_price_adjustments(self, qc, conditional_lines, employee):
        """Convenience wrapper — CONDITIONAL lines with a price deduction."""
        return self.create_for_qc_lines(
            qc, conditional_lines, DebitNoteReasonType.PRICE_ADJUSTMENT, employee,
        )

    @transaction.atomic
    def create_for_qc_lines(self, qc, lines, reason_type, employee):
        """
        Create the DRAFT Debit Note(s) for a set of QC lines under one reason.

        RETURN / SCRAP : amount = rejected_qty × quarantine avg unit cost
        PRICE_ADJUSTMENT: amount = line.price_adjustment (value-only, qty 0)

        A supplier purchase produces exactly one note. An employee-settled
        purchase has a different shop behind each line and no single supplier, so
        it produces one note per shop — the employee goes back to that shop with
        that shop's goods. The first note is returned (callers use the side
        effect, not the value).
        """
        if not lines:
            return None

        grn = qc.grn
        po = grn.purchase_order

        if po is not None and po.is_employee_settled:
            groups = {}
            for line in lines:
                grn_line = line.grn_line
                po_line = grn_line.po_line_item if grn_line is not None else None
                shop_id = po_line.challan.supplier_id if (po_line and po_line.challan_id) else None
                groups.setdefault(shop_id, []).append(line)
            notes = [
                self._create_qc_debit_note(qc, group, reason_type, employee, shop_id=shop_id)
                for shop_id, group in groups.items()
            ]
            return notes[0] if notes else None

        return self._create_qc_debit_note(qc, lines, reason_type, employee)

    def _create_qc_debit_note(self, qc, lines, reason_type, employee, shop_id=None):
        grn = qc.grn
        po = grn.purchase_order
        payable = getattr(grn, 'payable_record', None)
        warehouse = grn.warehouse
        is_price_adjustment = reason_type == DebitNoteReasonType.PRICE_ADJUSTMENT

        supplier_id = shop_id if shop_id is not None else (po.supplier_id if po else None)
        if supplier_id is None:
            raise ValidationError(
                'This rejection cannot be attributed to a shop: the receipt line does not '
                'belong to any shop bill.'
            )

        if payable is not None:
            currency = payable.currency
            exchange_rate = payable.exchange_rate
            ap_account = payable.ap_account
        else:
            # An employee-settled purchase has no payable: the money is recovered
            # from the shop by the buyer, against the employee purchase account.
            from procurement.purchase_payable.models import ProcurementAccountingConfig
            config = ProcurementAccountingConfig.objects.filter(company=qc.company).first()
            currency = po.purchase_currency if po else None
            exchange_rate = (po.exchange_rate if po else None) or Decimal('1')
            ap_account = config.employee_purchase_account if config else None

        debit_note = ProcurementDebitNote(
            company=qc.company,
            grn=grn,
            qc_inspection=qc,
            purchase_order=po,
            supplier_id=supplier_id,
            purchase_payable=payable,
            reason_type=reason_type,
            currency=currency,
            exchange_rate=exchange_rate,
            status=DebitNoteStatus.DRAFT,
            ap_account=ap_account,
            is_system_created=True,
            created_by=employee,
            last_updated_by=employee,
        )
        debit_note.save()

        total = _ZERO
        for idx, line in enumerate(lines, start=1):
            if is_price_adjustment:
                qty = _ZERO
                unit_cost = _ZERO
                line_total = (line.price_adjustment or _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)
            else:
                qty = line.rejected_quantity or _ZERO
                unit_cost = self._quarantine_unit_cost(line.item, warehouse)
                line_total = (qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
            total += line_total

            ProcurementDebitNoteLineItem.objects.create(
                debit_note=debit_note,
                line_no=idx,
                qc_line=line,
                grn_line=line.grn_line,
                item=line.item,
                quantity=qty,
                unit_cost=unit_cost,
                gross_amount=line_total,
                tax_amount=_ZERO,
                line_total=line_total,
            )

        ProcurementDebitNote.objects.filter(pk=debit_note.pk).update(
            gross_amount=total, total_amount=total, total_amount_base=total,
        )
        debit_note.refresh_from_db()
        logger.info('Debit Note %s (%s) created for QC %s (total %s).',
                    debit_note.debit_note_no, reason_type, qc.qc_no, total)
        return debit_note

    # ── Submit for approval ───────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, debit_note, employee):
        if debit_note.status != DebitNoteStatus.DRAFT:
            raise ValidationError(
                f'Debit Note must be in DRAFT before submitting for approval. '
                f'Current status: {debit_note.get_status_display()}.'
            )

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        ProcurementDebitNote.objects.filter(pk=debit_note.pk).update(
            status=DebitNoteStatus.PENDING_APPROVAL, last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(debit_note)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Debit Note Approval Required: {debit_note.debit_note_no}'
        description = f'Debit Note {debit_note.debit_note_no} requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(debit_note.pk),
        ).exists()
        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(debit_note)
            ERPSignatoryApproval.notify_current_layer(debit_note, title, description, model_name)
        else:
            # The note's own company: a multi-company submitter must not route it through their home chain.
            engine = ERPSignatoryEngine.objects.get(task_content_type=content_type, company=debit_note.company,
                is_active=True, location__isnull=True)
            ERPSignatoryApproval.create_approvals_for_task(debit_note, engine, {})

    # ── Signatory callbacks ───────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        debit_note = ProcurementDebitNote.objects.select_related(
            'grn__warehouse', 'purchase_order__supplier', 'company', 'purchase_payable',
        ).prefetch_related(
            'line_items__item__sub_category__category', 'line_items__qc_line',
        ).get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(debit_note)
        approver = final_approver.action_by if final_approver else None

        service = DebitNoteService()
        service._execute_posting_cascade(debit_note, approver)

        DebitNoteService._notify_inspector(
            debit_note,
            title=f'Debit Note {debit_note.debit_note_no} Approved',
            description=f'Debit Note {debit_note.debit_note_no} for GRN {debit_note.grn.grn_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        debit_note = ProcurementDebitNote.objects.get(pk=task_object_id)
        ProcurementDebitNote.objects.filter(pk=debit_note.pk).update(
            status=DebitNoteStatus.REJECTED, rejected_at=timezone.now(),
        )
        logger.info('Debit Note %s rejected via signatory workflow.', debit_note.debit_note_no)
        DebitNoteService._notify_inspector(
            debit_note,
            title=f'Debit Note {debit_note.debit_note_no} Rejected',
            description=f'Debit Note {debit_note.debit_note_no} for GRN {debit_note.grn.grn_no} has been rejected.',
        )

    @staticmethod
    def get_main_status(task_object_id):
        debit_note = ProcurementDebitNote.objects.get(pk=task_object_id)
        return debit_note.status.lower()
    
    @staticmethod
    def _notify_inspector(db: ProcurementDebitNote, title: str, description: str):
        notified_by = db.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Procurement Debit Note')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=db.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    # ── Posting cascade ───────────────────────────────────────────────────────

    def _execute_posting_cascade(self, debit_note, approver):
        """Move stock per reason, post the GL journal, and reduce the payable."""
        reason = debit_note.reason_type

        # A. Stock effect per reason — capture exact base value moved per line
        line_values = {}
        for line in debit_note.line_items.select_related('qc_line').all():
            if not line.qc_line_id:
                continue
            if reason == DebitNoteReasonType.RETURN:
                value = self._stock_service.withdraw_for_return(
                    line.qc_line, line.quantity or _ZERO, approver)
            elif reason == DebitNoteReasonType.SCRAP:
                value = self._stock_service.withdraw_for_scrap(
                    line.qc_line, line.quantity or _ZERO, approver)
            else:  # PRICE_ADJUSTMENT — value-only reduction of AVAILABLE stock
                value = self._stock_service.adjust_available_value(
                    line.qc_line, line.line_total or _ZERO, approver)
            line_values[str(line.pk)] = value

        # B. Split each supplier claim between GR-IR (not yet billed) and AP (already billed).
        #    An employee-settled purchase has neither: nothing was billed and no
        #    payable exists, so the whole claim goes against the buyer's account
        #    and the split step is skipped entirely.
        po = debit_note.purchase_order
        is_employee_settled = po is not None and po.is_employee_settled
        splits = {}
        if reason != DebitNoteReasonType.SCRAP and not is_employee_settled:
            from procurement.purchase_debit_note.utils.debit_note_split import split_debit_note_line
            for line in debit_note.line_items.select_related('grn_line__po_line_item__purchase_order').all():
                value = line_values.get(str(line.pk))
                split = split_debit_note_line(line, line.line_total if value is None else value)
                splits[str(line.pk)] = split
                ProcurementDebitNoteLineItem.objects.filter(pk=line.pk).update(
                    clearing_amount_base=split['clearing'], ap_amount_base=split['ap'],
                    vat_amount_base=split['vat'], ait_amount_base=split['ait'],
                    variance_amount_base=split['variance'], bill_credits=split['bill_credits'],
                )

        # C. Journal (SUBMITTED for Finance to verify and post)
        journal_entry, posted_total = self._journal_service.post_debit_note_journal(
            debit_note, line_values, splits,
        )

        # D. The receipt's open GR-IR shrinks by the unbilled part; bills by the credit on theirs.
        #    Scrap is an internal loss: the supplier is owed exactly as before.
        if reason != DebitNoteReasonType.SCRAP and not is_employee_settled:
            self._reduce_payable(debit_note, sum((s['clearing'] for s in splits.values()), _ZERO))
            self._credit_bills(splits)

        # E. Finalize debit note
        ProcurementDebitNote.objects.filter(pk=debit_note.pk).update(
            status=DebitNoteStatus.POSTED,
            journal_entry=journal_entry,
            gross_amount=posted_total,
            total_amount=posted_total,
            total_amount_base=posted_total,
        )
        logger.info('Debit Note %s (%s) posted. Value: %s | Journal: %s',
                    debit_note.debit_note_no, reason, posted_total,
                    getattr(journal_entry, 'doc_no', '?'))

        # F. An inter-company supplier is a sister company: mirror the claim into its books.
        from accounting.intercompany.utils.intercompany_service import on_debit_note_posted
        on_debit_note_posted(ProcurementDebitNote.objects.get(pk=debit_note.pk))

    def _reduce_payable(self, debit_note, amount):
        from procurement.purchase_payable.models import PurchasePayableRecord
        payable = debit_note.purchase_payable
        if not payable:
            return
        new_gross = max(_ZERO, (payable.gross_amount or _ZERO) - amount)
        new_clearing = max(_ZERO, (payable.clearing_amount or _ZERO) - amount)
        new_total = max(_ZERO, (payable.total_amount or _ZERO) - amount)
        new_total_base = max(_ZERO, (payable.total_amount_base or _ZERO) - amount)
        PurchasePayableRecord.objects.filter(pk=payable.pk).update(
            gross_amount=new_gross,
            # The debit note debits GR-IR by the returned value, so the open clearing shrinks too.
            clearing_amount=new_clearing,
            total_amount=new_total,
            total_amount_base=new_total_base,
        )

    @staticmethod
    def _credit_bills(splits):
        from procurement.vendor_bill.models import VendorBill
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        per_bill = {}
        for split in splits.values():
            for credit in split['bill_credits']:
                per_bill[credit['vendor_bill']] = per_bill.get(credit['vendor_bill'], _ZERO) + Decimal(credit['amount'])
        for bill_id, amount in per_bill.items():
            bill = VendorBill.objects.select_for_update().get(pk=bill_id)
            bill.credited_amount = (bill.credited_amount or _ZERO) + amount
            bill.save(update_fields=['credited_amount'])
            VendorBillService.refresh_payment_status(bill)
            # Credit beyond what the bill still owed is money the supplier owes back: it stays a
            # debit in AP (the voucher above) and becomes a usable supplier credit.
            from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
            VendorAdvanceService.sync_bill_excess_credit(bill)

    def _quarantine_unit_cost(self, item, warehouse):
        balance = WarehouseStockBalance.objects.filter(
            item=item, warehouse=warehouse, stock_status=StockStatus.QUARANTINE,
        ).first()
        return (balance.average_unit_cost if balance else _ZERO) or _ZERO
