"""
Delivery lifecycle (O-04).

    create_from_order   a DRAFT delivery for some open quantity of an approved order
    update_delivery     header (vehicle, driver, ticket…) and line quantities while DRAFT
    dispatch            credit re-check → stock out → COGS voucher (or MaterialIssue for own projects)
                        → order line delivered quantities → reservations re-held for what is left
    mark_delivered      arrival time, who signed, POD notes
    reverse             stock back at the dispatch cost, voucher reversed/voided, order rolled back
    cancel              DRAFT only

Exposure provider ``delivered_not_invoiced`` and the Customer 360 ``deliveries`` section live here.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from customer_management.utils.credit_service import check_credit
from inventory_management.stock_management.models import StockMovementType, StockStatus
from inventory_management.stock_management.utils import reservation_service, serial_service
from inventory_management.stock_management.utils.batch_service import resolve_out_batch
from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
from sales.delivery.models import (
    MAX_POD_FILES, SHIPPED, Delivery, DeliveryAttachment, DeliveryLine, DeliveryStatus,
)
from sales.sales_order.models import OPEN, SalesOrder, SalesOrderLine, SalesOrderStatus, SalesOrderType
from sales.sales_order.utils import sales_order_service as order_service

ZERO = Decimal('0')
CENT = Decimal('0.01')
HEADER_FIELDS = ('delivery_date', 'vehicle_no', 'driver_name', 'driver_phone', 'ticket_no', 'ship_to', 'notes')


def _d(value):
    return Decimal(str(value if value not in (None, '') else 0))


# ── create / edit ───────────────────────────────────────────────────────────────────────────────

def _check_order(order):
    if order.status not in OPEN or order.status == SalesOrderStatus.ON_HOLD:
        raise ValidationError(f'Sales order {order.order_no} is {order.get_status_display().lower()}; '
                              'only an open order can be delivered.')
    if order.order_type == SalesOrderType.BLANKET:
        raise ValidationError('A blanket order is delivered through its call-off orders.')
    if order.order_type == SalesOrderType.SERVICE:
        raise ValidationError('A service order has nothing to deliver from a store; invoice it instead.')


def pending_quantity(order_line, exclude=None):
    """Quantity of this order line already on other DRAFT deliveries."""
    qs = DeliveryLine.objects.filter(sales_order_line=order_line, delivery__status=DeliveryStatus.DRAFT)
    if exclude is not None:
        qs = qs.exclude(delivery=exclude)
    return qs.aggregate(t=Sum('quantity'))['t'] or ZERO


def deliverable_quantity(order_line, exclude=None):
    return max(ZERO, order_line.open_quantity - pending_quantity(order_line, exclude))


def deliverable_lines(order):
    """Order lines that can still go on a delivery, with what is left."""
    rows = []
    for line in order.lines.select_related('item', 'uom', 'warehouse'):
        if not line.item.is_stock_item:
            continue
        rows.append({'id': str(line.pk), 'line_no': line.line_no, 'item_name': line.item.name,
                     'uom_symbol': line.uom.symbol, 'warehouse': str(line.warehouse_id or ''),
                     'warehouse_name': getattr(line.warehouse, 'name', None),
                     'ordered': line.quantity, 'delivered': line.delivered_quantity,
                     'left': deliverable_quantity(line), 'is_batch_tracked': line.item.is_batch_tracked,
                     'is_serial_tracked': line.item.is_serial_tracked})
    return rows


def _write_lines(delivery, order, selections):
    from inventory_management.stock_management.utils.bin_resolver import resolve_bin
    if not selections:
        raise ValidationError('Choose at least one line and quantity to deliver.')
    delivery.lines.all().delete()
    seen = set()
    for n, row in enumerate(selections, start=1):
        line = SalesOrderLine.objects.select_related('item', 'uom').filter(
            sales_order=order, pk=row.get('line')).first()
        if line is None:
            raise ValidationError('A selected line is not on this sales order.')
        if line.pk in seen:
            raise ValidationError(f'{line.item.name} is selected twice.')
        seen.add(line.pk)
        if not line.item.is_stock_item:
            raise ValidationError(f'{line.item.name} is not a stock item; invoice it from the order instead.')
        if line.warehouse_id and line.warehouse_id != delivery.warehouse_id:
            raise ValidationError(f'{line.item.name} ships from {line.warehouse.name}; '
                                  'make a separate delivery for each warehouse.')
        quantity = _d(row.get('quantity'))
        left = deliverable_quantity(line, exclude=delivery)
        if quantity <= ZERO:
            raise ValidationError(f'{line.item.name}: enter a quantity above zero.')
        if quantity > left:
            raise ValidationError(f'{line.item.name}: only {left:,.3f} {line.uom.symbol} is left to deliver.')
        base = to_base_quantity(line.item, quantity, line.uom)
        serials = row.get('serial_numbers') or []
        serial_service.validate_line_serials(line.item, base, serials)
        DeliveryLine.objects.create(
            delivery=delivery, line_no=n, sales_order_line=line, item=line.item, uom=line.uom,
            quantity=quantity, base_quantity=base, bin=resolve_bin(delivery.warehouse, row.get('bin')),
            batch_id=row.get('batch') or None, serial_numbers=serials)


def _resolve_warehouse(order, selections, warehouse):
    if warehouse is not None:
        if not order_service.company_warehouses(order.company).filter(pk=warehouse.pk).exists():
            raise ValidationError(f'{warehouse.name} belongs to another company.')
        return warehouse
    first = SalesOrderLine.objects.filter(sales_order=order, pk=(selections or [{}])[0].get('line')).first()
    warehouse = (first.warehouse if first and first.warehouse_id else None) or order.warehouse
    if warehouse is None:
        raise ValidationError({'warehouse': 'Choose the warehouse the goods leave from.'})
    return warehouse


@transaction.atomic
def create_from_order(order, employee, selections, header=None):
    header = header or {}
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    _check_order(order)
    delivery = Delivery(
        company=order.company, sales_order=order, customer=order.customer,
        warehouse=_resolve_warehouse(order, selections, header.get('warehouse')),
        ship_to=header.get('ship_to') or order.ship_to,
        delivery_date=header.get('delivery_date') or timezone.localdate(),
        created_by=employee, last_updated_by=employee)
    for field in HEADER_FIELDS[1:]:
        if field != 'ship_to' and header.get(field) is not None:
            setattr(delivery, field, header[field])
    delivery.save()
    _write_lines(delivery, order, selections)
    return delivery


@transaction.atomic
def update_delivery(delivery, employee, header, selections=None):
    delivery = Delivery.objects.select_for_update().get(pk=delivery.pk)
    if delivery.status != DeliveryStatus.DRAFT:
        raise ValidationError('Only a draft delivery can be changed.')
    for field in HEADER_FIELDS:
        if field in header:
            setattr(delivery, field, header[field])
    delivery.last_updated_by = employee
    delivery.save()
    if selections is not None:
        _write_lines(delivery, delivery.sales_order, selections)
    return delivery


@transaction.atomic
def cancel(delivery, employee, reason=''):
    delivery = Delivery.objects.select_for_update().get(pk=delivery.pk)
    if delivery.status != DeliveryStatus.DRAFT:
        raise ValidationError('Only a draft delivery can be cancelled; reverse a dispatched one.')
    delivery.status, delivery.cancel_reason, delivery.last_updated_by = DeliveryStatus.CANCELLED, reason or '', employee
    delivery.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return delivery


# ── dispatch ────────────────────────────────────────────────────────────────────────────────────

def _credit_gate(delivery, can_override_credit):
    order = delivery.sales_order
    if not order.needs_credit_check:
        return
    decision = check_credit(order.customer, ZERO)
    if not decision.allowed and not can_override_credit:
        raise ValidationError(f'Credit blocked: {decision.message} Someone allowed to override credit '
                              'must dispatch this delivery.')


def _settle_reservations(lines):
    """The SO-line reservation covers this dispatch: consume it; what stays open is re-held after."""
    for line in {l.sales_order_line for l in lines}:
        if line.reserved_quantity:
            reservation_service.consume_for_source(line)
            line.reserved_quantity = ZERO
            line.save(update_fields=['reserved_quantity'])


def _issue_stock(delivery, lines, employee):
    movement = StockMovementService()
    total = ZERO
    for line in lines:
        batch = resolve_out_batch(line.item, delivery.warehouse, line.base_quantity, bin=line.bin,
                                  batch_id=line.batch_id)
        ledger, unit_cost, value = movement.apply_out(
            company=delivery.company, item=line.item, warehouse=delivery.warehouse,
            movement_type=StockMovementType.SALES_ISSUE, stock_status=StockStatus.AVAILABLE,
            bin=line.bin, batch=batch, date=delivery.delivery_date, quantity=line.base_quantity,
            source_links={'delivery': delivery, 'delivery_line': line}, employee=employee)
        serial_service.consume_serials_out(ledger, line.item, line.serial_numbers)
        line.batch, line.unit_cost, line.total_cost = batch, unit_cost, value
        line.save(update_fields=['batch', 'unit_cost', 'total_cost'])
        total += value
    return total


def _post_cogs(delivery, lines, employee):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(delivery.company)
    store = ResolversAndValidators().resolve_warehouse_subsidiary(delivery.company, delivery.warehouse)
    entries = []
    for line in lines:
        text = f'{line.item.name} — {delivery.delivery_no}'
        entries.append({'account': accounts.cogs(line.item), 'debit': line.total_cost,
                        'description': f'Cost of sales {text}'})
        entries.append({'account': accounts.inventory(line.item), 'credit': line.total_cost,
                        'subsidiary_entity': store, 'description': f'Relieve inventory {text}'})
    entry = build_system_voucher(
        company=delivery.company, journal=accounts.delivery_journal(), date=delivery.delivery_date,
        source='SALES_DELIVERY', document=delivery, lines=entries, cost_center=accounts.cost_center(),
        narration=f'Delivery {delivery.delivery_no} to {delivery.customer.customer_name} '
                  f'(SO {delivery.sales_order.order_no})',
        reference=delivery.delivery_no, employee=employee)
    from inventory_management.stock_management.models import InventoryStockLedger
    InventoryStockLedger.objects.filter(delivery=delivery).update(journal_entry=entry)
    return entry


def _project_cost_center(delivery):
    from cost_center.models import CostCenter
    order = delivery.sales_order
    cc = CostCenter.objects.filter(cost_center_project=order.project).order_by('id').first()
    if cc is None:
        raise ValidationError(f'Project {order.project} has no cost center; add one before supplying it.')
    return cc


def _issue_to_project(delivery, lines, employee):
    """Own-project supply: a MaterialIssue does the stock, WIP/direct cost, BOQ and its voucher."""
    from inventory_management.material_issue.models import MaterialIssue, MaterialIssueStatus
    from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
    order = delivery.sales_order
    service = MaterialIssueService()
    issue = service.create_freeform(delivery.company, employee, {
        'warehouse_id': delivery.warehouse_id, 'project_code': order.project_id,
        'cost_center_id': _project_cost_center(delivery).pk,
        # Material issues refuse a date after today in UTC; the delivery may be dated in local time.
        'issue_date': min(delivery.delivery_date, timezone.now().date()),
        'purpose': f'Supply against {order.order_no} / {delivery.delivery_no}',
        'remarks': f'Delivery {delivery.delivery_no}',
        'lines': [{'item_id': l.item_id, 'quantity': l.base_quantity, 'bin_id': l.bin_id, 'batch_id': l.batch_id,
                   'serial_numbers': l.serial_numbers} for l in lines],
    })
    MaterialIssue.objects.filter(pk=issue.pk).update(status=MaterialIssueStatus.PENDING_APPROVAL)
    issue.refresh_from_db()
    # The delivery is the approval: the order was approved and the dispatcher releases the goods.
    service._execute_issue_cascade(issue, employee)
    issue.refresh_from_db()
    issued = list(issue.line_items.order_by('line_no'))
    total = ZERO
    for line, source in zip(lines, issued + [None] * (len(lines) - len(issued))):
        line.unit_cost = source.unit_cost if source else ZERO
        line.total_cost = (line.unit_cost * line.base_quantity).quantize(Decimal('0.001'), ROUND_HALF_UP)
        line.batch_id = source.batch_id if source else line.batch_id
        line.save(update_fields=['unit_cost', 'total_cost', 'batch'])
        total += line.total_cost
    delivery.material_issue = issue
    delivery.journal_entry_id = issue.journal_entry_id
    return issue.issue_value_base or total


def _memo_values(lines):
    total = ZERO
    for line in lines:
        so_line = line.sales_order_line
        value = (so_line.net_amount * line.quantity / so_line.quantity).quantize(CENT, ROUND_HALF_UP) \
            if so_line.quantity else ZERO
        line.memo_transfer_value = value
        line.save(update_fields=['memo_transfer_value'])
        total += value
    return total


def _move_order(delivery, sign, employee):
    order = SalesOrder.objects.select_for_update().get(pk=delivery.sales_order_id)
    for line in delivery.lines.all():
        so_line = SalesOrderLine.objects.select_for_update().get(pk=line.sales_order_line_id)
        so_line.delivered_quantity = max(ZERO, so_line.delivered_quantity + sign * line.quantity)
        so_line.save(update_fields=['delivered_quantity'])
    if order.status != SalesOrderStatus.ON_HOLD:
        order.status = order_service.progress_status(order)
        order.save(update_fields=['status', 'last_updated_at'])
    # Hold stock again for whatever is still open (less after a dispatch, more after a reversal).
    order_service.reserve_stock(order, employee)
    return order


@transaction.atomic
def dispatch(delivery, employee, can_override_credit=False):
    delivery = Delivery.objects.select_for_update().get(pk=delivery.pk)
    if delivery.status != DeliveryStatus.DRAFT:
        raise ValidationError(f'Delivery {delivery.delivery_no} is already {delivery.get_status_display().lower()}.')
    _check_order(delivery.sales_order)
    lines = list(delivery.lines.select_related('item', 'uom', 'bin', 'sales_order_line'))
    if not lines:
        raise ValidationError('The delivery has no lines.')
    for line in lines:
        so_line = SalesOrderLine.objects.get(pk=line.sales_order_line_id)
        if line.quantity > so_line.open_quantity:
            raise ValidationError(f'{line.item.name}: only {so_line.open_quantity:,.3f} is still open on the order.')
    _credit_gate(delivery, can_override_credit)
    _settle_reservations(lines)
    if delivery.is_internal:
        delivery.cogs_amount = _issue_to_project(delivery, lines, employee)
        delivery.memo_transfer_value = _memo_values(lines)
    else:
        delivery.cogs_amount = _issue_stock(delivery, lines, employee)
        delivery.journal_entry = _post_cogs(delivery, lines, employee)
    delivery.status, delivery.dispatched_at, delivery.dispatched_by = (
        DeliveryStatus.DISPATCHED, delivery.dispatched_at or timezone.now(), employee)
    delivery.last_updated_by = employee
    delivery.save()
    _move_order(delivery, 1, employee)
    from accounting.intercompany.utils.intercompany_service import on_delivery_dispatched
    on_delivery_dispatched(delivery)
    return delivery


@transaction.atomic
def mark_delivered(delivery, employee, arrived_at=None, received_by='', notes=''):
    delivery = Delivery.objects.select_for_update().get(pk=delivery.pk)
    if delivery.status != DeliveryStatus.DISPATCHED:
        raise ValidationError('Only a dispatched delivery can be marked delivered.')
    if not (received_by or '').strip():
        raise ValidationError({'received_by': 'Who received the goods on site?'})
    arrived_at = arrived_at or timezone.now()
    if delivery.dispatched_at and arrived_at < delivery.dispatched_at:
        raise ValidationError({'arrived_at': 'Arrival cannot be before dispatch.'})
    delivery.status, delivery.arrived_at = DeliveryStatus.DELIVERED, arrived_at
    delivery.received_by, delivery.pod_notes, delivery.last_updated_by = received_by.strip(), notes or '', employee
    delivery.save()
    return delivery


# ── reverse ─────────────────────────────────────────────────────────────────────────────────────

def _return_stock(delivery, employee):
    movement = StockMovementService()
    for line in delivery.lines.select_related('item', 'bin', 'batch'):
        ledger, _ = movement.apply_in(
            company=delivery.company, item=line.item, warehouse=delivery.warehouse,
            movement_type=StockMovementType.SALES_ISSUE_REVERSAL, stock_status=StockStatus.AVAILABLE,
            bin=line.bin, batch=line.batch, date=timezone.localdate(), quantity=line.base_quantity,
            unit_cost=line.unit_cost, source_links={'delivery': delivery, 'delivery_line': line},
            is_reversal=True, employee=employee)
        serial_service.register_serials_in(ledger, line.item, line.serial_numbers, company=delivery.company)


@transaction.atomic
def reverse(delivery, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    delivery = Delivery.objects.select_for_update().get(pk=delivery.pk)
    if delivery.status not in SHIPPED:
        raise ValidationError('Only a dispatched or delivered delivery can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    if delivery.lines.filter(invoiced_quantity__gt=0).exists():
        raise ValidationError('This delivery has been invoiced. Reverse the invoice first.')
    if delivery.is_internal:
        from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
        MaterialIssueService().reverse(delivery.material_issue, employee, f'Delivery {delivery.delivery_no}: {reason}')
    else:
        _return_stock(delivery, employee)
        reverse_or_void_voucher(delivery.journal_entry, timezone.localdate(),
                                f'Reversal of delivery {delivery.delivery_no}: {reason}', employee=employee)
    delivery.status, delivery.reverse_reason, delivery.last_updated_by = (
        DeliveryStatus.REVERSED, reason.strip(), employee)
    delivery.save(update_fields=['status', 'reverse_reason', 'last_updated_by', 'last_updated_at'])
    _move_order(delivery, -1, employee)
    from accounting.intercompany.utils.intercompany_service import on_delivery_reversed
    on_delivery_reversed(delivery)
    return delivery


# ── proof of delivery ───────────────────────────────────────────────────────────────────────────

@transaction.atomic
def add_attachments(delivery, employee, files, description=''):
    from accounting.voucher_attachments.validators import validate_attachment
    files = [f for f in (files or []) if f]
    if not files:
        raise ValidationError('Choose at least one file to upload.')
    if delivery.status in (DeliveryStatus.CANCELLED, DeliveryStatus.REVERSED):
        raise ValidationError('Files cannot be added to a cancelled or reversed delivery.')
    if delivery.attachments.count() + len(files) > MAX_POD_FILES:
        raise ValidationError(f'A delivery holds at most {MAX_POD_FILES} files.')
    created = []
    for upload in files:
        meta = validate_attachment(upload)
        if delivery.attachments.filter(sha256=meta['sha256']).exists():
            raise ValidationError(f'"{meta["original_name"]}" is already attached.')
        created.append(DeliveryAttachment.objects.create(
            delivery=delivery, file=upload, description=(description or '')[:255], uploaded_by=employee, **meta))
    return created


def remove_attachment(delivery, attachment_id):
    attachment = delivery.attachments.filter(pk=attachment_id).first()
    if attachment is None:
        raise ValidationError('That file is not attached to this delivery.')
    attachment.delete()


# ── print, exposure, Customer 360 ───────────────────────────────────────────────────────────────

def challan(delivery):
    """What the delivery challan / truck ticket prints."""
    order = delivery.sales_order
    customer = delivery.customer
    return {
        'company': delivery.company.company_name, 'delivery_no': delivery.delivery_no,
        'date': delivery.delivery_date, 'order_no': order.order_no, 'customer_reference': order.customer_reference,
        'customer': {'name': customer.customer_name, 'code': customer.customer_code, 'bin': customer.bin_no},
        'ship_to': str(delivery.ship_to) if delivery.ship_to else '',
        'warehouse': delivery.warehouse.name, 'vehicle_no': delivery.vehicle_no,
        'driver_name': delivery.driver_name, 'driver_phone': delivery.driver_phone, 'ticket_no': delivery.ticket_no,
        'dispatched_at': delivery.dispatched_at, 'arrived_at': delivery.arrived_at,
        'received_by': delivery.received_by, 'status': delivery.status,
        'lines': [{'line_no': l.line_no, 'item': l.item.name, 'sku': l.item.sku, 'quantity': l.quantity,
                   'uom': l.uom.symbol, 'batch': getattr(l.batch, 'batch_number', None),
                   'serial_numbers': l.serial_numbers}
                  for l in delivery.lines.select_related('item', 'uom', 'batch')],
    }


def delivered_not_invoiced_value(customer, exclude=None):
    """Base value of goods delivered on open/delivered orders and not yet invoiced (at order price).

    Measured per order line as delivered − invoiced, so an order invoiced ahead of delivery is never
    counted twice (``open_orders`` already stops at the larger of delivered and invoiced)."""
    lines = (SalesOrderLine.objects.filter(sales_order__customer=customer, delivered_quantity__gt=0)
             .exclude(sales_order__order_type__in=(SalesOrderType.INTERNAL_PROJECT, SalesOrderType.BLANKET))
             .exclude(sales_order__status=SalesOrderStatus.CANCELLED)
             .select_related('sales_order'))
    total = ZERO
    for line in lines:
        gap = line.delivered_quantity - line.invoiced_quantity
        if gap > ZERO and line.quantity:
            total += line.line_total * gap / line.quantity * line.sales_order.exchange_rate
    return total.quantize(CENT, ROUND_HALF_UP)


def customer_deliveries(customer):
    rows = Delivery.objects.filter(customer=customer).select_related('sales_order').order_by(
        '-delivery_date', '-created_at')[:10]
    return [{'id': str(d.pk), 'delivery_no': d.delivery_no, 'order_no': d.sales_order.order_no,
             'date': d.delivery_date, 'vehicle_no': d.vehicle_no, 'status': d.status} for d in rows]
