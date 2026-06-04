"""
Vendor Bill Service
===================
Lifecycle + posting cascade for Vendor Bills (3-way match → real AP).

  create_bill()           → build a DRAFT bill from selected GRN lines
  update_bill()           → edit a DRAFT bill's invoice values
  submit_for_approval()   → DRAFT → PENDING_APPROVAL (blocks on EXCEPTION lines)
  post_approval_logic()   → signatory callback → posting cascade → POSTED
  post_rejection_logic()  → signatory callback → REJECTED
  get_main_status()       → current status for the signatory layer
  reverse()               → POSTED → REVERSED (rolls back GL + billing counters)

Mirrors DebitNoteService / GRNApprovalService conventions.
"""

import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst

from procurement.vendor_bill.models import (
    VendorBill, VendorBillLineItem, BillStatus, MatchStatus,
)
from procurement.vendor_bill.utils.three_way_match_service import ThreeWayMatchService
from procurement.vendor_bill.utils.vendor_bill_journal_service import (
    VendorBillJournalPostingService,
)

logger = logging.getLogger(__name__)

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


def _q(value):
    return (Decimal(value) if value is not None else _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)


class VendorBillService:

    def __init__(self):
        self._journal_service = VendorBillJournalPostingService()

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _company_for_po(po):
        from snapshot.models import CompanyModelSnapShot
        purchaser = po.purchaser
        if not purchaser:
            return None
        return CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first()

    def _tolerance(self, company):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        config = ProcurementAccountingConfig.objects.filter(company=company).first()
        return config.price_tolerance_percentage if config else _ZERO

    def _match_service(self, company):
        return ThreeWayMatchService(self._tolerance(company))

    # ── Billable GRN discovery ─────────────────────────────────────────────────

    @staticmethod
    def list_billable_grn_lines(supplier_id=None, purchase_order_id=None):
        """
        Return APPROVED, non-reversed GRN lines that still have quantity available
        to bill (received − already-billed > 0), optionally filtered by supplier/PO.
        """
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
        )

        qs = GoodsReceiptNoteLineItem.objects.select_related(
            'grn__purchase_order__supplier', 'po_line_item__item',
        ).filter(
            grn__status=GoodsReceiptNoteStatus.APPROVED,
            grn__is_reversed=False,
            grn__purchase_payable__isnull=False,
            received_quantity__gt=0,
        )
        if purchase_order_id:
            qs = qs.filter(grn__purchase_order_id=purchase_order_id)
        if supplier_id:
            qs = qs.filter(grn__purchase_order__supplier_id=supplier_id)

        results = []
        for line in qs:
            available = ThreeWayMatchService.available_to_bill(line)
            if available <= _ZERO:
                continue
            results.append((line, available))
        return results

    # ── Creation ───────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_bill(self, payload, employee):
        from procurement.purchase_order.models import PurchaseOrder
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem

        po_id = payload.get('purchase_order')
        if not po_id:
            raise ValidationError('purchase_order is required.')
        try:
            po = PurchaseOrder.objects.select_related(
                'supplier', 'purchase_currency', 'purchaser',
            ).get(pk=po_id)
        except PurchaseOrder.DoesNotExist:
            raise ValidationError('Purchase Order not found.')

        if not po.supplier_id:
            raise ValidationError('Purchase Order has no supplier assigned.')

        lines_payload = payload.get('line_items') or []
        if not lines_payload:
            raise ValidationError('At least one line item is required.')

        company = self._company_for_po(po)
        if not company:
            raise ValidationError('Could not resolve company for the Purchase Order.')

        exchange_rate = Decimal(str(payload.get('exchange_rate'))) if payload.get('exchange_rate') else (po.exchange_rate or Decimal('1'))

        bill = VendorBill(
            company=company,
            purchase_order=po,
            supplier=po.supplier,
            supplier_invoice_no=(payload.get('supplier_invoice_no') or '').strip(),
            supplier_invoice_date=payload.get('supplier_invoice_date'),
            supplier_invoice_received_date=payload.get('supplier_invoice_received_date'),
            currency=po.purchase_currency,
            exchange_rate=exchange_rate,
            other_charges=_q(payload.get('other_charges')),
            remarks=payload.get('remarks'),
            status=BillStatus.DRAFT,
            created_by=employee,
            last_updated_by=employee,
        )
        if not bill.supplier_invoice_no:
            raise ValidationError('supplier_invoice_no is required.')
        if not bill.supplier_invoice_date:
            raise ValidationError('supplier_invoice_date is required.')
        bill.save()

        payable_record_ids = set()
        for idx, lp in enumerate(lines_payload, start=1):
            grn_line_id = lp.get('grn_line')
            if not grn_line_id:
                raise ValidationError(f'Line {idx}: grn_line is required.')
            try:
                grn_line = GoodsReceiptNoteLineItem.objects.select_related(
                    'grn__purchase_payable', 'po_line_item__item',
                ).get(pk=grn_line_id)
            except GoodsReceiptNoteLineItem.DoesNotExist:
                raise ValidationError(f'Line {idx}: GRN line not found.')

            grn = grn_line.grn
            if grn.purchase_order_id != po.pk:
                raise ValidationError(f'Line {idx}: GRN line does not belong to PO {po.po_no}.')
            if grn.status != 'APPROVED' or grn.is_reversed:
                raise ValidationError(f'Line {idx}: GRN {grn.grn_no} is not an approved, active receipt.')
            if not grn.purchase_payable_id:
                raise ValidationError(f'Line {idx}: GRN {grn.grn_no} has no payable record to bill against.')

            po_line = grn_line.po_line_item
            billed_quantity = _q(lp.get('billed_quantity'))
            if billed_quantity <= _ZERO:
                raise ValidationError(f'Line {idx}: billed_quantity must be greater than zero.')

            invoice_unit_price = _q(lp.get('invoice_unit_price') if lp.get('invoice_unit_price') is not None else po_line.unit_price)
            clearing_unit_cost = (Decimal(po_line.unit_price or _ZERO) * exchange_rate).quantize(
                Decimal('0.000001'), rounding=ROUND_HALF_UP)

            VendorBillLineItem.objects.create(
                vendor_bill=bill,
                line_no=idx,
                grn_line=grn_line,
                po_line=po_line,
                item=po_line.item,
                po_unit_price=_q(po_line.unit_price),
                received_quantity=_q(grn_line.received_quantity),
                clearing_unit_cost=clearing_unit_cost,
                billed_quantity=billed_quantity,
                invoice_unit_price=invoice_unit_price,
                vat_percentage=Decimal(str(lp.get('vat_percentage') or 0)),
                ait_percentage=Decimal(str(lp.get('ait_percentage') or 0)),
                discount_amount=_q(lp.get('discount_amount')),
            )
            payable_record_ids.add(grn.purchase_payable_id)

        if payable_record_ids:
            bill.payable_records.set(list(payable_record_ids))

        # Compute amounts + match status
        self._match_service(company).evaluate(bill, persist=True)
        bill.refresh_from_db()
        logger.info('Vendor Bill %s created for PO %s (%s lines).',
                    bill.bill_no, po.po_no, len(lines_payload))
        return bill

    @transaction.atomic
    def update_bill(self, bill, payload, employee):
        if bill.status != BillStatus.DRAFT:
            raise ValidationError(
                f'Only DRAFT bills can be edited. Current status: {bill.get_status_display()}.'
            )

        header_fields = {}
        for field in ('supplier_invoice_no', 'supplier_invoice_date',
                      'supplier_invoice_received_date', 'remarks'):
            if field in payload:
                header_fields[field] = payload[field]
        if 'other_charges' in payload:
            header_fields['other_charges'] = _q(payload['other_charges'])
        if payload.get('exchange_rate'):
            header_fields['exchange_rate'] = Decimal(str(payload['exchange_rate']))
        header_fields['last_updated_by'] = employee
        if header_fields:
            VendorBill.objects.filter(pk=bill.pk).update(**header_fields)

        # Per-line edits (by line id)
        for lp in (payload.get('line_items') or []):
            line_id = lp.get('id')
            if not line_id:
                continue
            updates = {}
            if lp.get('invoice_unit_price') is not None:
                updates['invoice_unit_price'] = _q(lp['invoice_unit_price'])
            if lp.get('billed_quantity') is not None:
                updates['billed_quantity'] = _q(lp['billed_quantity'])
            if lp.get('vat_percentage') is not None:
                updates['vat_percentage'] = Decimal(str(lp['vat_percentage']))
            if lp.get('ait_percentage') is not None:
                updates['ait_percentage'] = Decimal(str(lp['ait_percentage']))
            if lp.get('discount_amount') is not None:
                updates['discount_amount'] = _q(lp['discount_amount'])
            if updates:
                VendorBillLineItem.objects.filter(pk=line_id, vendor_bill=bill).update(**updates)

        bill.refresh_from_db()
        self._match_service(bill.company).evaluate(bill, persist=True)
        bill.refresh_from_db()
        return bill

    # ── Submit for approval ────────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, bill, employee):
        if bill.status != BillStatus.DRAFT:
            raise ValidationError(
                f'Vendor Bill must be in DRAFT before submitting for approval. '
                f'Current status: {bill.get_status_display()}.'
            )
        if not bill.line_items.exists():
            raise ValidationError('Cannot submit a bill with no line items.')

        stats = self._match_service(bill.company).evaluate(bill, persist=True)
        if stats['match_status'] == MatchStatus.EXCEPTION:
            exception_lines = [l['line_no'] for l in stats['lines'] if l['match_status'] == MatchStatus.EXCEPTION]
            raise ValidationError(
                'Three-way match failed: line(s) '
                f'{exception_lines} are over the price tolerance or over-billed. '
                'Correct the bill or raise a debit note before submitting.'
            )

        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval

        VendorBill.objects.filter(pk=bill.pk).update(
            status=BillStatus.PENDING_APPROVAL, last_updated_by=employee,
        )

        content_type = ContentType.objects.get_for_model(bill)
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f'Vendor Bill Approval Required: {bill.bill_no}'
        description = f'Vendor Bill {bill.bill_no} ({bill.supplier_invoice_no}) requires approval.'

        has_previous = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(bill.pk),
        ).exists()
        if has_previous:
            ERPSignatoryApproval.reset_all_approvals(bill)
            ERPSignatoryApproval.notify_current_layer(bill, title, description, model_name)
        else:
            company_ref_id = employee.company_reference_id if employee else None
            engine = ERPSignatoryEngine.objects.get(
                task_content_type=content_type,
                company__reference_id=company_ref_id,
            )
            ERPSignatoryApproval.create_approvals_for_task(bill, engine, {})

    # ── Signatory callbacks ─────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        bill = VendorBill.objects.select_related(
            'company', 'supplier', 'purchase_order',
        ).prefetch_related('line_items__po_line', 'line_items__grn_line__grn').get(pk=task_object_id)

        final_approver = ERPSignatoryApproval.get_final_approver(bill)
        approver = final_approver.action_by if final_approver else None

        VendorBillService()._execute_posting_cascade(bill, approver)

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        bill = VendorBill.objects.get(pk=task_object_id)
        VendorBill.objects.filter(pk=bill.pk).update(
            status=BillStatus.REJECTED, rejected_at=timezone.now(),
        )
        logger.info('Vendor Bill %s rejected via signatory workflow.', bill.bill_no)

    @staticmethod
    def get_main_status(task_object_id):
        bill = VendorBill.objects.get(pk=task_object_id)
        return bill.status.lower()

    # ── Posting cascade ──────────────────────────────────────────────────────────

    def _execute_posting_cascade(self, bill, approver):
        # 1. Re-validate the three-way match
        stats = self._match_service(bill.company).evaluate(bill, persist=True)
        bill.refresh_from_db()
        if stats['match_status'] == MatchStatus.EXCEPTION:
            raise ValidationError('Cannot post: three-way match has unresolved exceptions.')

        from procurement.purchase_payable.models import ProcurementAccountingConfig

        # 2. Post the GL entry
        journal_entry, _clearing_total = self._journal_service.post_vendor_bill_journal(bill)

        config = ProcurementAccountingConfig.objects.get(company=bill.company)

        # 3. Update GR-IR clearing records (billed_amount + status)
        self._update_payable_records(bill)

        # 4. Update PO billing counters + status
        self._update_po_billing(bill)

        # 5. Finalize bill
        VendorBill.objects.filter(pk=bill.pk).update(
            status=BillStatus.POSTED,
            journal_entry=journal_entry,
            ap_account=config.grni_ap_account,
            clearing_account=config.default_ap_account,
        )

        self._log(bill, 'BILL_POSTED', approver,
                  f'Vendor Bill {bill.bill_no} posted to AP (journal {getattr(journal_entry, "doc_no", "?")}).')
        logger.info('Vendor Bill %s posted. Journal: %s', bill.bill_no,
                    getattr(journal_entry, 'doc_no', '?'))

    def _update_payable_records(self, bill):
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus

        rate = Decimal(bill.exchange_rate or Decimal('1'))
        # Sum billed goods value (base) per payable record
        record_increments = defaultdict(lambda: _ZERO)
        for line in bill.line_items.select_related('grn_line__grn').all():
            payable_id = line.grn_line.grn.purchase_payable_id
            if not payable_id:
                continue
            po_unit_price_base = Decimal(line.po_unit_price or _ZERO) * rate
            record_increments[payable_id] += _q(Decimal(line.billed_quantity or _ZERO) * po_unit_price_base)

        for payable_id, increment in record_increments.items():
            payable = PurchasePayableRecord.objects.get(pk=payable_id)
            new_billed = _q((payable.billed_amount or _ZERO) + increment)
            updates = {'billed_amount': new_billed}
            # Fully billed when billed goods value reaches the clearing goods value
            if new_billed >= (payable.gross_amount or _ZERO) and payable.status != PayableStatus.REVERSED:
                updates['status'] = PayableStatus.BILLED
            PurchasePayableRecord.objects.filter(pk=payable_id).update(**updates)

    def _update_po_billing(self, bill):
        from procurement.purchase_order.models import PurchaseOrderLineItems

        for line in bill.line_items.all():
            PurchaseOrderLineItems.objects.filter(pk=line.po_line_id).update(
                billed_quantity=(line.po_line.billed_quantity or _ZERO) + Decimal(line.billed_quantity or _ZERO)
            )
        self._recompute_po_status(bill.purchase_order)

    @staticmethod
    def _recompute_po_status(po):
        from procurement.purchase_order.models import (
            PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
        )

        # Do not override terminal/administrative statuses
        protected = {
            PurchaseOrderStatusChoices.CANCELLED, PurchaseOrderStatusChoices.CLOSED,
            PurchaseOrderStatusChoices.DRAFT, PurchaseOrderStatusChoices.PENDING_APPROVAL,
            PurchaseOrderStatusChoices.REJECTED,
        }
        if po.status in protected:
            return

        po_lines = list(PurchaseOrderLineItems.objects.filter(purchase_order=po))
        any_billed = any((l.billed_quantity or _ZERO) > _ZERO for l in po_lines)
        all_billed = po_lines and all((l.billed_quantity or _ZERO) >= l.ordered_quantity for l in po_lines)
        any_received = any((l.received_quantity or _ZERO) > _ZERO for l in po_lines)
        all_received = po_lines and all((l.received_quantity or _ZERO) >= l.ordered_quantity for l in po_lines)

        if any_billed and all_billed:
            new_status = PurchaseOrderStatusChoices.FULLY_BILLED
        elif any_billed:
            new_status = PurchaseOrderStatusChoices.PARTIALLY_BILLED
        elif all_received:
            new_status = PurchaseOrderStatusChoices.FULLY_RECEIVED
        elif any_received:
            new_status = PurchaseOrderStatusChoices.PARTIALLY_RECEIVED
        else:
            new_status = PurchaseOrderStatusChoices.APPROVED

        if new_status != po.status:
            PurchaseOrder.objects.filter(pk=po.pk).update(status=new_status)

    # ── Reversal ─────────────────────────────────────────────────────────────────

    @transaction.atomic
    def reverse(self, bill, employee, reason):
        if bill.status != BillStatus.POSTED:
            raise ValidationError(
                f'Only POSTED bills can be reversed. Current status: {bill.get_status_display()}.'
            )
        if not reason:
            raise ValidationError('A reversal reason is required.')

        from accounting.journal.posting_engine import PostingEngine
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus
        from procurement.purchase_order.models import PurchaseOrderLineItems

        # A. Reverse the journal entry
        if bill.journal_entry_id:
            PostingEngine().reverse_entry(
                original=bill.journal_entry,
                reversal_date=timezone.now().date(),
                reason=f'Reversal of Vendor Bill {bill.bill_no}: {reason}',
            )

        # B. Roll back clearing records
        rate = Decimal(bill.exchange_rate or Decimal('1'))
        record_decrements = defaultdict(lambda: _ZERO)
        for line in bill.line_items.select_related('grn_line__grn').all():
            payable_id = line.grn_line.grn.purchase_payable_id
            if not payable_id:
                continue
            po_unit_price_base = Decimal(line.po_unit_price or _ZERO) * rate
            record_decrements[payable_id] += _q(Decimal(line.billed_quantity or _ZERO) * po_unit_price_base)
        for payable_id, decrement in record_decrements.items():
            payable = PurchasePayableRecord.objects.get(pk=payable_id)
            new_billed = max(_ZERO, _q((payable.billed_amount or _ZERO) - decrement))
            updates = {'billed_amount': new_billed}
            if payable.status == PayableStatus.BILLED and new_billed < (payable.gross_amount or _ZERO):
                updates['status'] = PayableStatus.OUTSTANDING
            PurchasePayableRecord.objects.filter(pk=payable_id).update(**updates)

        # C. Roll back PO billing counters
        for line in bill.line_items.all():
            po_line = PurchaseOrderLineItems.objects.get(pk=line.po_line_id)
            new_billed = max(_ZERO, (po_line.billed_quantity or _ZERO) - Decimal(line.billed_quantity or _ZERO))
            PurchaseOrderLineItems.objects.filter(pk=po_line.pk).update(billed_quantity=new_billed)
        bill.purchase_order.refresh_from_db()
        self._recompute_po_status(bill.purchase_order)

        # D. Finalize
        VendorBill.objects.filter(pk=bill.pk).update(
            status=BillStatus.REVERSED, last_updated_by=employee,
            remarks=(bill.remarks or '') + f'\n[Reversed] {reason}',
        )
        self._log(bill, 'BILL_REVERSED', employee,
                  f'Vendor Bill {bill.bill_no} reversed: {reason}')
        logger.info('Vendor Bill %s reversed. Reason: %s', bill.bill_no, reason)

    # ── Transaction log ──────────────────────────────────────────────────────────

    @staticmethod
    def _log(bill, transaction_type, employee, description):
        try:
            from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
            TransactionLogUtils.log(
                transaction_type=transaction_type,
                description=description,
                purchase_order=bill.purchase_order,
                vendor_bill=bill,
                performed_by=employee,
                metadata={'bill_no': bill.bill_no, 'supplier_invoice_no': bill.supplier_invoice_no},
            )
        except Exception:
            logger.warning('Vendor Bill transaction log failed silently.', exc_info=True)
