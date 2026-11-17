"""
Sales return lifecycle (O-07).

    returnable_lines   what each line of a delivery can still be taken back for, billed or not
    create_return      a DRAFT return of chosen delivery lines (against an invoice when they were billed)
    update_return      header and lines while DRAFT
    receive            stock back in at the cost it left at → Dr Inventory / Cr COGS → a DRAFT credit
                       note for the billed lines
    reverse            stock out again, voucher reversed/voided (refused while its credit note stands)
    cancel             DRAFT only

A return of goods that were never invoiced needs no credit note: the quantity simply stops being
billable (``invoice_service.delivery_line_left``).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from inventory_management.stock_management.models import InventoryStockLedger, StockMovementType, StockStatus
from inventory_management.stock_management.utils import serial_service
from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
from sales.delivery.models import SHIPPED, Delivery, DeliveryLine
from sales.sales_invoice.models import InvoiceStatus
from sales.sales_return.models import (
    NOTE_DEAD, NOTE_EDITABLE, NoteStatus, ReturnCondition, ReturnStatus, SalesReturn, SalesReturnLine,
)

ZERO = Decimal('0')
QTY = Decimal('0.001')
LIVE = (ReturnStatus.DRAFT, ReturnStatus.RECEIVED)
HEADER_FIELDS = ('return_date', 'reason', 'notes')


def _d(value):
    return Decimal(str(value if value not in (None, '') else 0))


def _live_returned(filter_kwargs, exclude=None):
    qs = SalesReturnLine.objects.filter(sales_return__status__in=LIVE, **filter_kwargs)
    if exclude is not None:
        qs = qs.exclude(sales_return=exclude)
    return qs.aggregate(t=Sum('quantity'))['t'] or ZERO


def _billed_left(invoice_line, exclude=None):
    """Billed quantity of an invoice line not yet taken back."""
    return max(ZERO, invoice_line.quantity - _live_returned({'invoice_line': invoice_line}, exclude))


def _unbilled_left(delivery_line, exclude=None):
    """Delivered quantity neither invoiced, on a pending invoice, nor already taken back unbilled."""
    from sales.sales_invoice.utils.invoice_service import _pending
    left = (delivery_line.quantity - delivery_line.invoiced_quantity
            - _pending({'delivery_line': delivery_line})
            - _live_returned({'delivery_line': delivery_line, 'invoice_line__isnull': True}, exclude))
    return max(ZERO, left)


def _check_delivery(delivery):
    if delivery.status not in SHIPPED:
        raise ValidationError(f'{delivery.delivery_no} has not been dispatched; nothing can come back from it.')
    if delivery.is_internal:
        raise ValidationError('Own-project supply comes back through a material return, not a sales return.')


def _check_invoice(invoice, delivery):
    if invoice is None:
        return
    if invoice.status != InvoiceStatus.POSTED:
        raise ValidationError(f'Invoice {invoice.invoice_no} is not posted.')
    if invoice.customer_id != delivery.customer_id:
        raise ValidationError('The invoice is for another customer.')
    if not invoice.lines.filter(delivery_line__delivery=delivery).exists():
        raise ValidationError(f'Invoice {invoice.invoice_no} does not bill {delivery.delivery_no}.')


def returnable_lines(delivery, invoice=None):
    rows = []
    for line in delivery.lines.select_related('item', 'uom'):
        invoice_line = invoice.lines.filter(delivery_line=line).first() if invoice is not None else None
        left = _billed_left(invoice_line) if invoice_line else _unbilled_left(line)
        rows.append({'id': str(line.pk), 'line_no': line.line_no, 'item_name': line.item.name,
                     'uom_symbol': line.uom.symbol, 'delivered': line.quantity, 'invoiced': line.invoiced_quantity,
                     'returned': line.returned_quantity, 'invoice_line': str(invoice_line.pk) if invoice_line else None,
                     'unit_price': invoice_line.unit_price if invoice_line else None,
                     'serial_numbers': line.serial_numbers, 'returnable': left})
    return rows


def _write_lines(sales_return, selections):
    if not selections:
        raise ValidationError('Choose at least one line and quantity to take back.')
    delivery, invoice = sales_return.delivery, sales_return.invoice
    sales_return.lines.all().delete()
    seen = set()
    for n, row in enumerate(selections, start=1):
        line = DeliveryLine.objects.select_related('item', 'uom').filter(
            delivery=delivery, pk=row.get('delivery_line')).first()
        if line is None:
            raise ValidationError(f'A selected line is not on {delivery.delivery_no}.')
        if line.pk in seen:
            raise ValidationError(f'{line.item.name} is selected twice.')
        seen.add(line.pk)
        quantity = _d(row.get('quantity'))
        if quantity <= ZERO:
            raise ValidationError(f'{line.item.name}: enter a quantity above zero.')
        invoice_line = None
        if invoice is not None:
            invoice_line = invoice.lines.filter(delivery_line=line).first()
            if invoice_line is None:
                raise ValidationError(f'{line.item.name} on {delivery.delivery_no} is not on invoice '
                                      f'{invoice.invoice_no}.')
            left = _billed_left(invoice_line, exclude=sales_return)
            what = f'invoiced on {invoice.invoice_no}'
        else:
            left = _unbilled_left(line, exclude=sales_return)
            what = 'delivered and not invoiced (return invoiced goods against their invoice)'
        left = min(left, max(ZERO, line.quantity - _live_returned({'delivery_line': line}, sales_return)))
        if quantity > left:
            raise ValidationError(f'{line.item.name}: only {left:,.3f} {line.uom.symbol} {what} can come back.')
        condition = row.get('condition') or ReturnCondition.GOOD
        if condition not in ReturnCondition.values:
            raise ValidationError(f'{line.item.name}: choose the condition the goods came back in.')
        base = (line.base_quantity * quantity / line.quantity).quantize(QTY, ROUND_HALF_UP)
        serials = row.get('serial_numbers')
        if serials is None:
            serials = line.serial_numbers if quantity == line.quantity else []
        if set(serials) - set(line.serial_numbers or []):
            raise ValidationError(f'{line.item.name}: those serial numbers did not leave on {delivery.delivery_no}.')
        serial_service.validate_line_serials(line.item, base, serials)
        SalesReturnLine.objects.create(
            sales_return=sales_return, line_no=n, delivery_line=line, invoice_line=invoice_line, item=line.item,
            uom=line.uom, quantity=quantity, base_quantity=base, condition=condition, bin=line.bin,
            batch=line.batch, serial_numbers=serials, unit_cost=line.unit_cost,
            total_cost=(line.unit_cost * base).quantize(QTY, ROUND_HALF_UP))


def _apply_header(sales_return, header):
    for field in HEADER_FIELDS:
        if field in header and header[field] is not None:
            setattr(sales_return, field, header[field])
    warehouse = header.get('warehouse')
    if warehouse is not None:
        from sales.sales_order.utils.sales_order_service import company_warehouses
        if not company_warehouses(sales_return.company).filter(pk=warehouse.pk).exists():
            raise ValidationError({'warehouse': f'{warehouse.name} belongs to another company.'})
        sales_return.warehouse = warehouse


@transaction.atomic
def create_return(delivery, employee, selections, header=None):
    header = header or {}
    delivery = Delivery.objects.select_for_update().select_related('sales_order').get(pk=delivery.pk)
    _check_delivery(delivery)
    invoice = header.get('invoice')
    _check_invoice(invoice, delivery)
    sales_return = SalesReturn(company=delivery.company, customer=delivery.customer, delivery=delivery,
                               invoice=invoice, warehouse=delivery.warehouse,
                               return_date=header.get('return_date') or timezone.localdate(),
                               created_by=employee, last_updated_by=employee)
    _apply_header(sales_return, header)
    sales_return.save()
    _write_lines(sales_return, selections)
    return sales_return


@transaction.atomic
def update_return(sales_return, employee, header, selections=None):
    sales_return = SalesReturn.objects.select_for_update().get(pk=sales_return.pk)
    if sales_return.status != ReturnStatus.DRAFT:
        raise ValidationError('Only a draft return can be changed.')
    _apply_header(sales_return, header or {})
    sales_return.last_updated_by = employee
    sales_return.save()
    if selections is not None:
        _write_lines(sales_return, selections)
    return sales_return


def _stock_status(line):
    return StockStatus.QUARANTINE if line.condition == ReturnCondition.DAMAGED else StockStatus.AVAILABLE


def _post_cost(sales_return, lines, employee):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(sales_return.company)
    store = ResolversAndValidators().resolve_warehouse_subsidiary(sales_return.company, sales_return.warehouse)
    entries = []
    for line in lines:
        text = f'{line.item.name} — {sales_return.return_no}'
        entries.append({'account': accounts.inventory(line.item), 'debit': line.total_cost,
                        'subsidiary_entity': store, 'description': f'Goods returned {text}'})
        entries.append({'account': accounts.cogs(line.item), 'credit': line.total_cost,
                        'description': f'Cost of sales reversed {text}'})
    entry = build_system_voucher(
        company=sales_return.company, journal=accounts.delivery_journal(), date=sales_return.return_date,
        source='SALES_RETURN', document=sales_return, lines=entries, cost_center=accounts.cost_center(),
        narration=f'Sales return {sales_return.return_no} from {sales_return.customer.customer_name} '
                  f'(delivery {sales_return.delivery.delivery_no})',
        reference=sales_return.return_no, employee=employee)
    InventoryStockLedger.objects.filter(sales_return=sales_return).update(journal_entry=entry)
    return entry


@transaction.atomic
def receive(sales_return, employee):
    sales_return = SalesReturn.objects.select_for_update(of=('self',)).select_related('delivery', 'invoice').get(
        pk=sales_return.pk)
    if sales_return.status != ReturnStatus.DRAFT:
        raise ValidationError('Only a draft return can be received.')
    lines = list(sales_return.lines.select_related('item', 'delivery_line', 'invoice_line', 'bin', 'batch'))
    if not lines:
        raise ValidationError('Add at least one line.')
    # Quantities may have moved since the draft was saved (another return, an invoice).
    _write_lines(sales_return, [{'delivery_line': l.delivery_line_id, 'quantity': l.quantity,
                                 'condition': l.condition, 'serial_numbers': l.serial_numbers} for l in lines])
    lines = list(sales_return.lines.select_related('item', 'delivery_line', 'bin', 'batch'))
    movement = StockMovementService()
    total = ZERO
    for line in lines:
        ledger, value = movement.apply_in(
            company=sales_return.company, item=line.item, warehouse=sales_return.warehouse,
            movement_type=StockMovementType.SALES_RETURN, stock_status=_stock_status(line), bin=line.bin,
            batch=line.batch, date=sales_return.return_date, quantity=line.base_quantity, unit_cost=line.unit_cost,
            source_links={'sales_return': sales_return, 'sales_return_line': line}, employee=employee)
        serial_service.register_serials_in(ledger, line.item, line.serial_numbers, company=sales_return.company)
        total += value
        d_line = DeliveryLine.objects.select_for_update().get(pk=line.delivery_line_id)
        d_line.returned_quantity += line.quantity
        d_line.save(update_fields=['returned_quantity'])
    sales_return.total_cost = total
    sales_return.journal_entry = _post_cost(sales_return, lines, employee) if total > ZERO else None
    sales_return.status, sales_return.received_by, sales_return.received_at = (
        ReturnStatus.RECEIVED, employee, timezone.now())
    sales_return.last_updated_by = employee
    sales_return.save()
    if sales_return.invoice_id:
        from sales.sales_return.utils.note_service import credit_note_from_return
        credit_note_from_return(sales_return, employee)
    from accounting.intercompany.utils.intercompany_service import on_return_received
    on_return_received(sales_return)
    return sales_return


@transaction.atomic
def reverse(sales_return, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    sales_return = SalesReturn.objects.select_for_update().get(pk=sales_return.pk)
    if sales_return.status != ReturnStatus.RECEIVED:
        raise ValidationError('Only a received return can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    note = getattr(sales_return, 'credit_note', None)
    if note is not None and note.status not in NOTE_DEAD:
        if note.status not in NOTE_EDITABLE:
            raise ValidationError(f'Credit note {note.note_no} is {note.get_status_display().lower()}. '
                                  'Reverse it first.')
        note.status, note.cancel_reason, note.last_updated_by = (
            NoteStatus.CANCELLED, f'Return {sales_return.return_no} reversed', employee)
        note.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    movement = StockMovementService()
    for line in sales_return.lines.select_related('item', 'bin', 'batch'):
        ledger, _, _ = movement.apply_out(
            company=sales_return.company, item=line.item, warehouse=sales_return.warehouse,
            movement_type=StockMovementType.SALES_RETURN_REVERSAL, stock_status=_stock_status(line), bin=line.bin,
            batch=line.batch, date=timezone.localdate(), quantity=line.base_quantity, unit_cost=line.unit_cost,
            source_links={'sales_return': sales_return, 'sales_return_line': line}, is_reversal=True,
            recompute_avg=True, employee=employee)
        serial_service.consume_serials_out(ledger, line.item, line.serial_numbers)
        d_line = DeliveryLine.objects.select_for_update().get(pk=line.delivery_line_id)
        d_line.returned_quantity = max(ZERO, d_line.returned_quantity - line.quantity)
        d_line.save(update_fields=['returned_quantity'])
    if sales_return.journal_entry_id:
        reverse_or_void_voucher(sales_return.journal_entry, timezone.localdate(),
                                f'Reversal of sales return {sales_return.return_no}: {reason}', employee=employee)
    sales_return.status, sales_return.reverse_reason, sales_return.last_updated_by = (
        ReturnStatus.REVERSED, reason.strip(), employee)
    sales_return.save(update_fields=['status', 'reverse_reason', 'last_updated_by', 'last_updated_at'])
    from accounting.intercompany.utils.intercompany_service import on_return_ended
    on_return_ended(sales_return)
    return sales_return


@transaction.atomic
def cancel(sales_return, employee, reason=''):
    sales_return = SalesReturn.objects.select_for_update().get(pk=sales_return.pk)
    if sales_return.status != ReturnStatus.DRAFT:
        raise ValidationError('Only a draft return can be cancelled; reverse a received one.')
    sales_return.status, sales_return.cancel_reason, sales_return.last_updated_by = (
        ReturnStatus.CANCELLED, reason or '', employee)
    sales_return.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    from accounting.intercompany.utils.intercompany_service import on_return_ended
    on_return_ended(sales_return)
    return sales_return


def customer_returns(customer):
    rows = SalesReturn.objects.filter(customer=customer).select_related('delivery').order_by(
        '-return_date', '-created_at')[:10]
    return [{'id': str(r.pk), 'return_no': r.return_no, 'date': r.return_date, 'delivery_no': r.delivery.delivery_no,
             'total_cost': r.total_cost, 'status': r.status} for r in rows]
