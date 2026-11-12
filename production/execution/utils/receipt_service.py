"""
Production receipts: outputs into stock at the order's standard, after approval.

Values (per base unit, frozen at release): the main product at the order's standard unit cost, a
co-product at its share of the standard batch cost, a by-product at its recovery value, and scrap at
the value entered on the receipt. Dr each item's category inventory account / Cr WIP. Backflushed
components are issued in proportion to the main output first. ``qc_required`` puts everything in
QUARANTINE until QC releases it (or rejects it to scrap loss).
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from inventory_management.stock_management.models import InventoryStockLedger, StockMovementType, StockStatus
from inventory_management.stock_management.utils import serial_service
from inventory_management.stock_management.utils.batch_service import register_batch
from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

from production.execution.models import (
    RECEIPT_EDITABLE, IssueStatus, ProductionReceipt, ProductionReceiptLine, QCState, ReceiptStatus,
)
from production.execution.utils import issue_service, vouchers
from production.production_order.models import OutputRole, ProductionOrder, ProductionOrderOutput
from production.production_order.utils import production_order_service as orders
from production.production_setup.utils.production_accounts import ProductionAccounts

ZERO = Decimal('0')
HUNDRED = Decimal('100')
MOVEMENT = {
    OutputRole.MAIN: StockMovementType.PRODUCTION_RECEIPT,
    OutputRole.CO_PRODUCT: StockMovementType.BYPRODUCT_RECEIPT,
    OutputRole.BY_PRODUCT: StockMovementType.BYPRODUCT_RECEIPT,
    OutputRole.SCRAP: StockMovementType.SCRAP_RECEIPT,
}


def _d(value):
    return Decimal(str(value or 0))


def _output_for(order, raw, index):
    """The order output a line receives into; a SCRAP line names any item and its recovery value."""
    from inventory_management.models import Item
    if raw.get('output'):
        output = order.outputs.select_related('item').filter(pk=raw['output']).first()
        if output is None:
            raise ValidationError(f'Line {index}: that output is not on {order.order_no}.')
        return output
    if raw.get('role') != OutputRole.SCRAP:
        raise ValidationError(f'Line {index}: choose an output of the order, or receive the item as scrap.')
    item = Item.objects.filter(pk=raw.get('item'), company=order.company, is_service=False).first()
    if item is None:
        raise ValidationError(f'Line {index}: choose the scrap item.')
    value = _d(raw.get('unit_value'))
    if value < 0:
        raise ValidationError(f'Line {index}: the scrap value cannot be negative.')
    output = order.outputs.filter(item=item).first()
    if output is None:
        output = ProductionOrderOutput.objects.create(
            order=order, item=item, role=OutputRole.SCRAP, std_unit_value=value,
            position=order.outputs.count())
    elif output.role != OutputRole.SCRAP:
        raise ValidationError(f'Line {index}: {item.name} is already an output of the order; receive it as such.')
    else:
        output.std_unit_value = value
        output.save(update_fields=['std_unit_value'])
    return output


def _main_limit(order):
    from production.production_setup.models import ProductionAccountingConfig
    config = ProductionAccountingConfig.objects.filter(company=order.company).first()
    allowance = config.allow_over_production_percent if config else ZERO
    return order.quantity * (1 + allowance / HUNDRED)


def _check_main(order, quantity, exclude=None):
    pending = sum((l.quantity for l in ProductionReceiptLine.objects.filter(
        receipt__order=order, receipt__status=ReceiptStatus.PENDING_APPROVAL, output__role=OutputRole.MAIN)
        .exclude(receipt=exclude)), ZERO)
    limit = _main_limit(order)
    if order.received_quantity + pending + quantity > limit:
        raise ValidationError(
            f'{order.item.name}: receiving {quantity} would take output to '
            f'{order.received_quantity + pending + quantity}, over the limit of {limit.normalize():f} '
            '(order quantity plus the over-production allowance in Production Configuration).')


@transaction.atomic
def save_receipt(order, employee, data, receipt=None):
    from production.production_setup.serializers import company_warehouses
    # Callers may hold stale copies; decide on what is stored now.
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if receipt is not None:
        receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
        if not receipt.is_editable:
            raise ValidationError(f'A {receipt.get_status_display().lower()} receipt cannot be changed.')
    orders.ensure_active(order, 'receive into')
    raw_lines = data.get('lines') or []
    if not raw_lines:
        raise ValidationError('Add at least one output line.')
    lines, seen = [], set()
    for index, raw in enumerate(raw_lines, start=1):
        output = _output_for(order, raw, index)
        if output.pk in seen:
            raise ValidationError(f'{output.item.name} is listed twice.')
        seen.add(output.pk)
        quantity = _d(raw.get('quantity'))
        if quantity <= 0:
            raise ValidationError(f'{output.item.name} needs a quantity above zero.')
        serials = serial_service.validate_line_serials(output.item, quantity, raw.get('serial_numbers'))
        lines.append(ProductionReceiptLine(
            output=output, item=output.item, quantity=quantity, bin=raw.get('bin'),
            batch_number=(raw.get('batch_number') or '').strip(), manufacture_date=raw.get('manufacture_date'),
            expiry_date=raw.get('expiry_date'), serial_numbers=serials, position=index))
    main = sum((l.quantity for l in lines if l.output.role == OutputRole.MAIN), ZERO)
    _check_main(order, main, exclude=receipt)
    warehouse = data.get('warehouse') or getattr(receipt, 'warehouse', None) or order.warehouse
    if not company_warehouses(order.company).filter(pk=warehouse.pk).exists():
        raise ValidationError({'warehouse': 'Belongs to another company.'})
    if receipt is None:
        receipt = ProductionReceipt(company=order.company, order=order, created_by=employee)
    receipt.receipt_date = data.get('receipt_date') or receipt.receipt_date or timezone.localdate()
    if receipt.receipt_date > timezone.localdate():
        raise ValidationError({'receipt_date': 'Cannot be in the future.'})
    receipt.warehouse = warehouse
    receipt.qc_required = data.get('qc_required', receipt.qc_required)
    receipt.remarks = data.get('remarks', receipt.remarks)
    receipt.last_updated_by = employee
    receipt.save()
    receipt.lines.all().delete()
    for line in lines:
        line.receipt = receipt
    ProductionReceiptLine.objects.bulk_create(lines)
    return receipt


@transaction.atomic
def submit_receipt(receipt, employee):
    receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
    if not receipt.is_editable:
        raise ValidationError(f'{receipt.receipt_no} is {receipt.get_status_display().lower()}.')
    orders.ensure_active(receipt.order, 'receive into')
    if not receipt.lines.exists():
        raise ValidationError('Add at least one output line.')
    receipt.status, receipt.rejection_reason, receipt.last_updated_by = ReceiptStatus.PENDING_APPROVAL, '', employee
    receipt.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])
    order = receipt.order
    submit_for_signatory(
        receipt, employee, f'Production receipt {receipt.receipt_no}',
        f'Output of {order.order_no} ({order.item.name}) needs approval before it goes into stock.')
    return receipt


@transaction.atomic
def post_receipt(receipt, employee):
    receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
    if receipt.status != ReceiptStatus.PENDING_APPROVAL:
        raise ValidationError(f'{receipt.receipt_no} is not pending approval.')
    order = ProductionOrder.objects.select_for_update().get(pk=receipt.order_id)
    orders.ensure_active(order, 'receive into')
    lines = list(receipt.lines.select_related('item', 'output', 'bin'))
    main = sum((l.quantity for l in lines if l.output.role == OutputRole.MAIN), ZERO)
    _check_main(order, main, exclude=receipt)
    issue_service.backflush(receipt, main, employee)

    status = StockStatus.QUARANTINE if receipt.qc_required else StockStatus.AVAILABLE
    movement = StockMovementService()
    values = []
    for line in lines:
        output = ProductionOrderOutput.objects.select_for_update().get(pk=line.output_id)
        line.batch = register_batch(line.item, batch_number=line.batch_number,
                                    manufacture_date=line.manufacture_date, expiry_date=line.expiry_date)
        line.unit_value = output.std_unit_value
        ledger, line.total_value = movement.apply_in(
            company=receipt.company, item=line.item, warehouse=receipt.warehouse,
            movement_type=MOVEMENT[output.role], stock_status=status, bin=line.bin, batch=line.batch,
            date=receipt.receipt_date, quantity=line.quantity, unit_cost=line.unit_value,
            source_links={'production_receipt': receipt, 'production_receipt_line': line}, employee=employee)
        serial_service.register_serials_in(ledger, line.item, line.serial_numbers, company=receipt.company)
        line.qc_state = QCState.PENDING if receipt.qc_required else QCState.NOT_REQUIRED
        line.save(update_fields=['batch', 'unit_value', 'total_value', 'qc_state'])
        output.received_quantity += line.quantity
        output.received_value += line.total_value
        output.save(update_fields=['received_quantity', 'received_value'])
        values.append((line.item, line.total_value))

    text = f'Output of {order.order_no}'
    receipt.journal_entry = vouchers.post(
        order, source='PRODUCTION_RECEIPT', document=receipt, date=receipt.receipt_date,
        lines=vouchers.stock_lines(order, receipt.warehouse, values, into_wip=False, text=text),
        narration=f'{receipt.receipt_no}: {text} ({order.item.name})', reference=receipt.receipt_no,
        employee=employee)
    InventoryStockLedger.objects.filter(production_receipt=receipt).update(journal_entry=receipt.journal_entry)
    receipt.total_value = sum((v for _, v in values), ZERO)
    receipt.status, receipt.posted_at = ReceiptStatus.POSTED, timezone.now()
    receipt.approved_by, receipt.approved_at = employee, timezone.now()
    receipt.save()
    order.received_quantity += main
    order.save(update_fields=['received_quantity', 'last_updated_at'])
    orders.mark_started(order)
    return receipt


class ReceiptApprovalHandler:
    """Signatory callbacks (registered in ``production.execution.apps``)."""

    @staticmethod
    def post_approval_logic(task_object_id):
        receipt = ProductionReceipt.objects.get(pk=task_object_id)
        post_receipt(receipt, final_approver(receipt))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        receipt = ProductionReceipt.objects.select_for_update().get(pk=task_object_id)
        if receipt.status != ReceiptStatus.PENDING_APPROVAL:
            raise ValidationError(f'{receipt.receipt_no} is not pending approval.')
        rejected_by, reason = rejection_of(receipt)
        receipt.status, receipt.rejection_reason = ReceiptStatus.REJECTED, reason
        receipt.last_updated_by = rejected_by or receipt.last_updated_by
        receipt.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return ProductionReceipt.objects.get(pk=task_object_id).status.lower()


# ── QC ──────────────────────────────────────────────────────────────────────────────────────────

def _pending_lines(receipt, line_ids):
    if receipt.status != ReceiptStatus.POSTED:
        raise ValidationError(f'{receipt.receipt_no} is not posted.')
    qs = receipt.lines.select_related('item', 'bin', 'batch').filter(qc_state=QCState.PENDING)
    if line_ids:
        qs = qs.filter(pk__in=line_ids)
    lines = list(qs)
    if not lines:
        raise ValidationError('Nothing on this receipt is awaiting QC.')
    return lines


def _out_of_quarantine(receipt, line, movement_type, employee):
    return StockMovementService().apply_out(
        company=receipt.company, item=line.item, warehouse=receipt.warehouse, movement_type=movement_type,
        stock_status=StockStatus.QUARANTINE, bin=line.bin, batch=line.batch, date=timezone.localdate(),
        quantity=line.quantity, unit_cost=line.unit_value,
        source_links={'production_receipt': receipt, 'production_receipt_line': line}, employee=employee)


@transaction.atomic
def qc_release(receipt, employee, line_ids=None):
    receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
    for line in _pending_lines(receipt, line_ids):
        _out_of_quarantine(receipt, line, StockMovementType.QC_RELEASE_OUT, employee)
        StockMovementService().apply_in(
            company=receipt.company, item=line.item, warehouse=receipt.warehouse,
            movement_type=StockMovementType.QC_RELEASE_IN, stock_status=StockStatus.AVAILABLE, bin=line.bin,
            batch=line.batch, date=timezone.localdate(), quantity=line.quantity, unit_cost=line.unit_value,
            source_links={'production_receipt': receipt, 'production_receipt_line': line}, employee=employee)
        line.qc_state = QCState.RELEASED
        line.save(update_fields=['qc_state'])
    return receipt


@transaction.atomic
def qc_reject(receipt, employee, reason, line_ids=None):
    """Rejected output is written off: out of quarantine, Dr scrap loss / Cr inventory."""
    receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
    if not (reason or '').strip():
        raise ValidationError('Give a reason for rejecting.')
    accounts = ProductionAccounts(receipt.company)
    store = vouchers.store_entity(receipt.company, receipt.warehouse)
    for line in _pending_lines(receipt, line_ids):
        _out_of_quarantine(receipt, line, StockMovementType.QC_SCRAP_OUT, employee)
        text = f'QC reject {line.item.name} — {receipt.receipt_no}'
        # The line is the voucher's document: a receipt already owns its receipt voucher.
        vouchers.post(receipt.order, source='PRODUCTION_RECEIPT', document=line, date=timezone.localdate(),
                      lines=[{'account': accounts.scrap_loss(), 'debit': line.total_value, 'description': text},
                             {'account': accounts.inventory(line.item), 'credit': line.total_value,
                              'subsidiary_entity': store, 'description': text}],
                      narration=f'{receipt.receipt_no}: QC rejected {line.item.name} — {reason.strip()}',
                      reference=receipt.receipt_no, employee=employee)
        line.qc_state = QCState.REJECTED
        line.save(update_fields=['qc_state'])
    return receipt


# ── cancel ─────────────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def cancel_receipt(receipt, employee, reason):
    receipt = ProductionReceipt.objects.select_for_update().get(pk=receipt.pk)
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling.')
    if receipt.status in RECEIPT_EDITABLE:
        _drop_unused_scrap(receipt)
    elif receipt.status == ReceiptStatus.POSTED:
        _reverse_posted(receipt, employee, reason)
    else:
        raise ValidationError(f'A {receipt.get_status_display().lower()} receipt cannot be cancelled.')
    receipt.status, receipt.cancel_reason, receipt.last_updated_by = ReceiptStatus.CANCELLED, reason.strip(), employee
    receipt.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return receipt


@transaction.atomic
def delete_draft(receipt):
    if receipt.status != ReceiptStatus.DRAFT:
        raise ValidationError('Only a draft receipt can be deleted. Cancel it instead.')
    _drop_unused_scrap(receipt)
    receipt.delete()


def _drop_unused_scrap(receipt):
    for line in receipt.lines.select_related('output'):
        output = line.output
        if (output.role == OutputRole.SCRAP and not output.received_quantity
                and not output.receipt_lines.exclude(receipt=receipt).exists()):
            line.delete()
            output.delete()


def _reverse_posted(receipt, employee, reason):
    order = ProductionOrder.objects.select_for_update().get(pk=receipt.order_id)
    orders.ensure_active(order, 'change the receipts of')
    lines = list(receipt.lines.select_related('item', 'output', 'bin', 'batch'))
    if any(l.qc_state == QCState.REJECTED for l in lines):
        raise ValidationError('Part of this receipt was rejected by QC and written off; it cannot be cancelled.')
    main = ZERO
    for line in lines:
        status = StockStatus.QUARANTINE if line.qc_state == QCState.PENDING else StockStatus.AVAILABLE
        original = InventoryStockLedger.objects.filter(production_receipt_line=line, is_reversal=False).first()
        try:
            ledger, _, _ = StockMovementService().apply_out(
                company=receipt.company, item=line.item, warehouse=receipt.warehouse,
                movement_type=StockMovementType.PRODUCTION_RECEIPT_REVERSAL, stock_status=status, bin=line.bin,
                batch=line.batch, date=timezone.localdate(), quantity=line.quantity, unit_cost=line.unit_value,
                source_links={'production_receipt': receipt, 'production_receipt_line': line},
                is_reversal=True, reversal_of=original, employee=employee)
        except ValidationError as exc:
            raise ValidationError(f'{line.item.name} from {receipt.receipt_no} is no longer all in stock '
                                  f'({"; ".join(exc.messages)}).')
        serial_service.consume_serials_out(ledger, line.item, line.serial_numbers)
        output = ProductionOrderOutput.objects.select_for_update().get(pk=line.output_id)
        output.received_quantity -= line.quantity
        output.received_value -= line.total_value
        output.save(update_fields=['received_quantity', 'received_value'])
        if output.role == OutputRole.MAIN:
            main += line.quantity
    vouchers.reverse(receipt.journal_entry, f'Cancellation of {receipt.receipt_no}: {reason}', employee)
    for issue in receipt.backflush_issues.filter(status=IssueStatus.POSTED):
        issue_service.cancel_issue(issue, employee, f'{receipt.receipt_no} cancelled', from_receipt=True)
    order.received_quantity -= main
    order.save(update_fields=['received_quantity', 'last_updated_at'])
