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

    @staticmethod
    def _resolve_line_tax(lp, po_line):
        """
        Resolve a bill line's VAT/AIT tax codes + rates. Explicit payload wins; otherwise
        default from the source PO line's tax codes (so taxes are not retyped).
        Returns (vat_code_id, vat_pct, ait_code_id, ait_pct).
        """
        from accounting.tax_management.models import TaxCode

        vat_code_id = lp.get('vat_tax_code_id') or po_line.vat_tax_code_id
        ait_code_id = lp.get('ait_tax_code_id') or po_line.ait_tax_code_id

        def _rate(explicit, code_id, fallback):
            if explicit is not None:
                return Decimal(str(explicit))
            if code_id:
                code = TaxCode.objects.filter(pk=code_id).first()
                if code:
                    return code.rate
            return Decimal(str(fallback or 0))

        vat_pct = _rate(lp.get('vat_percentage'), vat_code_id, po_line.value_added_tax_percentage)
        ait_pct = _rate(lp.get('ait_percentage'), ait_code_id, po_line.advance_income_tax_percentage)
        return vat_code_id, vat_pct, ait_code_id, ait_pct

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

    @staticmethod
    def list_billable_landed_grns(supplier_id=None, purchase_order_id=None):
        """
        APPROVED GRNs whose landed-cost accrual is not yet fully cleared by FREIGHT bills
        (landed_cost_amount − billed_landed_amount > 0). Used to raise transporter bills.
        """
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNote, GoodsReceiptNoteStatus,
        )

        qs = GoodsReceiptNote.objects.select_related(
            'purchase_order__supplier', 'purchase_payable',
        ).filter(
            status=GoodsReceiptNoteStatus.APPROVED,
            is_reversed=False,
            purchase_payable__isnull=False,
        )
        if purchase_order_id:
            qs = qs.filter(purchase_order_id=purchase_order_id)
        if supplier_id:
            qs = qs.filter(purchase_order__supplier_id=supplier_id)

        results = []
        for grn in qs:
            payable = grn.purchase_payable
            remaining = (payable.landed_cost_amount or _ZERO) - (payable.billed_landed_amount or _ZERO)
            if remaining <= _ZERO:
                continue
            results.append((grn, remaining))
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

        from procurement.vendor_bill.models import BillType, ChargeType
        bill_type = payload.get('bill_type') or BillType.GOODS
        # A FREIGHT bill may target a transporter supplier different from the PO supplier.
        supplier = po.supplier
        if bill_type == BillType.FREIGHT and payload.get('supplier'):
            from supplier_management.models import Supplier
            supplier = Supplier.objects.filter(pk=payload['supplier']).first() or po.supplier

        bill = VendorBill(
            company=company,
            bill_type=bill_type,
            purchase_order=po,
            supplier=supplier,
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

            charge_type = lp.get('charge_type') or (
                ChargeType.FREIGHT if bill_type == BillType.FREIGHT else ChargeType.GOODS
            )
            vat_code_id, vat_pct, ait_code_id, ait_pct = self._resolve_line_tax(lp, po_line)

            VendorBillLineItem.objects.create(
                vendor_bill=bill,
                line_no=idx,
                charge_type=charge_type,
                grn_line=grn_line,
                po_line=po_line,
                item=po_line.item,
                po_unit_price=_q(po_line.unit_price),
                received_quantity=_q(grn_line.received_quantity),
                clearing_unit_cost=clearing_unit_cost,
                billed_quantity=billed_quantity,
                invoice_unit_price=invoice_unit_price,
                vat_tax_code_id=vat_code_id,
                vat_percentage=vat_pct,
                ait_tax_code_id=ait_code_id,
                ait_percentage=ait_pct,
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

    def _update_payable_records(self, bill, sign=1):
        """
        Reconcile the clearing records. GOODS lines move billed_amount (GR-IR clearing);
        FREIGHT/HANDLING lines move billed_landed_amount (landed-cost clearing). `sign` is
        +1 on posting, -1 on reversal.
        """
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus
        from procurement.vendor_bill.models import ChargeType

        rate = Decimal(bill.exchange_rate or Decimal('1'))
        goods_inc = defaultdict(lambda: _ZERO)
        landed_inc = defaultdict(lambda: _ZERO)
        for line in bill.line_items.select_related('grn_line__grn').all():
            payable_id = line.grn_line.grn.purchase_payable_id
            if not payable_id:
                continue
            if line.charge_type == ChargeType.GOODS:
                po_unit_price_base = Decimal(line.po_unit_price or _ZERO) * rate
                goods_inc[payable_id] += _q(Decimal(line.billed_quantity or _ZERO) * po_unit_price_base)
            else:
                invoice_base = Decimal(line.invoice_unit_price or _ZERO) * rate
                landed_inc[payable_id] += _q(Decimal(line.billed_quantity or _ZERO) * invoice_base)

        for payable_id in set(list(goods_inc.keys()) + list(landed_inc.keys())):
            payable = PurchasePayableRecord.objects.get(pk=payable_id)
            new_goods = max(_ZERO, _q((payable.billed_amount or _ZERO) + sign * goods_inc[payable_id]))
            new_landed = max(_ZERO, _q((payable.billed_landed_amount or _ZERO) + sign * landed_inc[payable_id]))
            updates = {'billed_amount': new_goods, 'billed_landed_amount': new_landed}
            if payable.status != PayableStatus.REVERSED:
                if new_goods >= (payable.gross_amount or _ZERO) and (payable.gross_amount or _ZERO) > _ZERO:
                    updates['status'] = PayableStatus.BILLED
                elif payable.status == PayableStatus.BILLED and new_goods < (payable.gross_amount or _ZERO):
                    updates['status'] = PayableStatus.OUTSTANDING
            PurchasePayableRecord.objects.filter(pk=payable_id).update(**updates)

    def _update_po_billing(self, bill, sign=1):
        """Only GOODS lines advance PO billed_quantity; freight does not bill the PO."""
        from procurement.purchase_order.models import PurchaseOrderLineItems
        from procurement.vendor_bill.models import ChargeType

        for line in bill.line_items.all():
            if line.charge_type != ChargeType.GOODS:
                continue
            current = line.po_line.billed_quantity or _ZERO
            new_qty = max(_ZERO, current + sign * Decimal(line.billed_quantity or _ZERO))
            PurchaseOrderLineItems.objects.filter(pk=line.po_line_id).update(billed_quantity=new_qty)
        bill.purchase_order.refresh_from_db()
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

        # A. Reverse the journal entry
        if bill.journal_entry_id:
            PostingEngine().reverse_entry(
                original=bill.journal_entry,
                reversal_date=timezone.now().date(),
                reason=f'Reversal of Vendor Bill {bill.bill_no}: {reason}',
            )

        # B. Roll back clearing records (goods + landed) and PO billing counters
        self._update_payable_records(bill, sign=-1)
        self._update_po_billing(bill, sign=-1)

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
