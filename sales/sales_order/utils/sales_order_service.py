"""
Sales order lifecycle.

    save_sales_order      create / edit a draft (or amend an open order: re-approval when it grows)
    submit_sales_order    credit check → CREDIT_HOLD, or → PENDING_APPROVAL + signatory chain
    release_credit        someone with ('sales-orders', 'override-credit') lets a held order through
    approve (handler)     APPROVED + stock reserved for the stock lines
    hold / unhold / close / cancel
    create_from_quotation, create_call_off
    link_advance / unlink_advance, proforma
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from customer_management.utils.credit_service import check_credit
from inventory_management.stock_management.utils import reservation_service
from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
from sales.common.document_service import write_document
from sales.quotation.models import CONVERTIBLE, QuotationStatus
from sales.sales_order.models import (
    AMENDABLE, EDITABLE, OPEN, CreditStatus, Fulfilment, SalesOrder, SalesOrderAdvance, SalesOrderLine,
    SalesOrderStatus, SalesOrderType,
)
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

ZERO = Decimal('0')
LINE_FIELDS = ('warehouse', 'fulfilment', 'requested_date', 'quotation_line', 'blanket_line')


# ── writing ─────────────────────────────────────────────────────────────────────────────────────

def _validate_type(order):
    customer = order.customer
    if order.order_type == SalesOrderType.INTERNAL_PROJECT and not order.project_id:
        raise ValidationError({'project': 'Choose the project this supply is for.'})
    if order.order_type == SalesOrderType.INTERCOMPANY and customer.customer_type != 'INTERCOMPANY':
        raise ValidationError({'customer': 'An inter-company order needs a sister-company (inter-company) customer.'})
    if order.order_type == SalesOrderType.BLANKET:
        if not order.valid_until:
            raise ValidationError({'valid_until': 'A blanket order needs the last date for call-offs.'})
        if order.valid_until < order.document_date:
            raise ValidationError({'valid_until': 'Cannot be before the order date.'})
    _check_warehouse(order, order.warehouse)


def company_warehouses(company):
    """Warehouses of ``company``: owned through their project or their cost center (no direct FK)."""
    from inventory_management.reports.base.domain import scope_to_company
    from inventory_management.warehouse_management.models import Warehouse
    return scope_to_company(Warehouse.objects.all(), company)


def _check_warehouse(order, warehouse):
    if warehouse is not None and not company_warehouses(order.company).filter(pk=warehouse.pk).exists():
        raise ValidationError({'warehouse': f'{warehouse.name} belongs to another company.'})


def _validate_lines(order):
    for line in order.lines.select_related('item', 'warehouse'):
        _check_warehouse(order, line.warehouse)
        if order.order_type == SalesOrderType.SERVICE and line.item.is_stock_item:
            raise ValidationError(f'{line.item.name} is a stock item; a service order takes service lines only.')
        if line.quantity < line.delivered_quantity:
            raise ValidationError(f'{line.item.name}: {line.delivered_quantity} is already delivered.')


def _refuse_delivered_removal(line):
    if line.delivered_quantity or line.invoiced_quantity:
        raise ValidationError(f'{line.item.name} has been delivered or invoiced and cannot be removed.')


def _line_defaults(order, data):
    for row in data.get('lines') or []:
        if not row.get('fulfilment'):
            row['fulfilment'] = Fulfilment.STOCK
        if row.get('warehouse') is None and order.warehouse_id:
            row['warehouse'] = order.warehouse
        if order.order_type in (SalesOrderType.SERVICE, SalesOrderType.BLANKET):
            row['warehouse'] = None if order.order_type == SalesOrderType.SERVICE else row.get('warehouse')


def _value_rises(before, order):
    """Did the amendment add a line or raise any line's quantity or price (or the total)?"""
    if order.grand_total > before['total']:
        return True
    for line in order.lines.all():
        old = before['lines'].get(str(line.pk))
        if old is None or line.quantity > old[0] or line.unit_price > old[1]:
            return True
    return False


def save_sales_order(order, data, employee, can_override_discount=False, can_override_credit=False):
    if order._state.adding or order.is_editable:
        data.setdefault('document_date', order.document_date or timezone.localdate())
        for field in ('order_type', 'warehouse', 'valid_until', 'requested_date', 'advance_percent'):
            if field in data:
                setattr(order, field, data.pop(field))
        if order.customer_id is None and data.get('customer') is None:
            raise ValidationError({'customer': 'Choose the customer.'})
        if 'customer' in data:
            order.customer = data['customer']
        if 'project' in data:
            order.project = data['project']
        order.document_date = data['document_date']
        _validate_type(order)
        _line_defaults(order, data)
        write_document(order, data, employee, can_override_discount, LINE_FIELDS, _refuse_delivered_removal)
        _validate_lines(order)
        if order.status == SalesOrderStatus.CREDIT_HOLD:
            # Changed after being held: it has to pass (or be released) again.
            order.status, order.credit_status = SalesOrderStatus.DRAFT, CreditStatus.NOT_CHECKED
            order.save(update_fields=['status', 'credit_status'])
        return order
    if order.status in AMENDABLE:
        return amend_sales_order(order, data, employee, can_override_discount, can_override_credit)
    raise ValidationError(f'A {order.get_status_display().lower()} order cannot be changed.')


@transaction.atomic
def amend_sales_order(order, data, employee, can_override_discount=False, can_override_credit=False):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in AMENDABLE:
        raise ValidationError(f'A {order.get_status_display().lower()} order cannot be amended.')
    for fixed in ('customer', 'order_type', 'currency', 'price_list', 'project'):
        if fixed in data and data[fixed] != getattr(order, fixed):
            raise ValidationError({fixed: 'Cannot change on an approved order. Cancel it and raise a new one.'})
        data.pop(fixed, None)
    for field in ('warehouse', 'valid_until', 'requested_date', 'advance_percent'):
        if field in data:
            setattr(order, field, data.pop(field))
    before = {'total': order.grand_total,
              'lines': {str(l.pk): (l.quantity, l.unit_price) for l in order.lines.all()}}
    _line_defaults(order, data)
    release_reservations(order)
    write_document(order, data, employee, can_override_discount, LINE_FIELDS, _refuse_delivered_removal)
    _validate_lines(order)
    order.amendment_no += 1
    order.save(update_fields=['amendment_no', 'last_updated_at'])
    if _value_rises(before, order):
        order.status = SalesOrderStatus.DRAFT
        order.save(update_fields=['status'])
        return submit_sales_order(order, employee, can_override_credit, resubmit=True)
    reserve_stock(order, employee)
    refresh_links(order)
    _mirror_intercompany(order)
    return order


# ── submit, credit, approval ────────────────────────────────────────────────────────────────────

@transaction.atomic
def submit_sales_order(order, employee, can_override_credit=False, resubmit=False):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in EDITABLE:
        raise ValidationError(f'Only a draft, rejected or held order can be submitted; this one is '
                              f'{order.get_status_display().lower()}.')
    if not order.lines.exists():
        raise ValidationError('Add at least one line before submitting.')
    if order.blanket_order_id:
        _check_call_off(order)
    if order.order_type == SalesOrderType.INTERCOMPANY:
        from accounting.intercompany.utils.intercompany_service import validate_order
        validate_order(order)
    if order.needs_credit_check:
        released = (order.credit_status == CreditStatus.RELEASED
                    and order.base_total <= order.credit_released_amount)
        if not released:
            decision = check_credit(order.customer, order.base_total, exclude=order)
            order.credit_message = decision.message
            if not decision.allowed and not can_override_credit:
                order.status, order.credit_status = SalesOrderStatus.CREDIT_HOLD, CreditStatus.BLOCKED
                order.last_updated_by = employee
                order.save(update_fields=['status', 'credit_status', 'credit_message', 'last_updated_by',
                                          'last_updated_at'])
                return order
            if not decision.allowed:
                order.credit_status = CreditStatus.RELEASED
                _record_release(order, employee, 'Submitted by a user who may override the credit limit.')
            else:
                order.credit_status = CreditStatus.WARNED if decision.message else CreditStatus.PASSED
    else:
        order.credit_status, order.credit_message = CreditStatus.NOT_REQUIRED, ''
    order.status = SalesOrderStatus.PENDING_APPROVAL
    order.rejection_reason = ''
    order.last_updated_by = employee
    order.save()
    what = f'Amendment {order.amendment_no} of sales order' if resubmit else 'Sales order'
    submit_for_signatory(
        order, employee, f'{what} {order.order_no}',
        f'{what} {order.order_no} for {order.customer.customer_name}, {order.grand_total:,.2f}, needs approval.'
        + (f' Credit: {order.credit_message}' if order.credit_message else ''))
    return order


def _record_release(order, employee, reason):
    order.credit_released_by = employee
    order.credit_released_at = timezone.now()
    order.credit_release_reason = reason
    order.credit_released_amount = order.base_total


@transaction.atomic
def release_credit(order, employee, reason):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != SalesOrderStatus.CREDIT_HOLD:
        raise ValidationError('Only an order on credit hold can be released.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for releasing the credit hold.')
    order.credit_status = CreditStatus.RELEASED
    _record_release(order, employee, reason.strip())
    order.status = SalesOrderStatus.DRAFT
    order.save()
    return submit_sales_order(order, employee)


@transaction.atomic
def approve_sales_order(order, approver=None):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != SalesOrderStatus.PENDING_APPROVAL:
        raise ValidationError(f'Sales order {order.order_no} is not pending approval.')
    order.approved_by = approver
    order.approved_at = timezone.now()
    order.status = progress_status(order)
    order.save(update_fields=['status', 'approved_by', 'approved_at', 'last_updated_at'])
    reserve_stock(order, approver)
    refresh_links(order)
    _mirror_intercompany(order)
    return order


def _end_intercompany(order, cancelled):
    if order.order_type == SalesOrderType.INTERCOMPANY:
        from accounting.intercompany.utils.intercompany_service import on_order_ended
        on_order_ended(order, cancelled)


def _mirror_intercompany(order):
    """Inter-company: the buyer's purchase order is created (or kept in step) with this order."""
    if order.order_type == SalesOrderType.INTERCOMPANY:
        from accounting.intercompany.utils.intercompany_service import on_order_approved
        on_order_approved(order)


class SalesOrderApprovalHandler:

    @staticmethod
    def post_approval_logic(task_object_id):
        order = SalesOrder.objects.get(pk=task_object_id)
        approve_sales_order(order, final_approver(order))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        order = SalesOrder.objects.select_for_update().get(pk=task_object_id)
        if order.status != SalesOrderStatus.PENDING_APPROVAL:
            raise ValidationError(f'Sales order {order.order_no} is not pending approval.')
        rejected_by, reason = rejection_of(order)
        order.status = SalesOrderStatus.REJECTED
        order.rejection_reason = reason
        order.last_updated_by = rejected_by or order.last_updated_by
        order.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return SalesOrder.objects.get(pk=task_object_id).status.lower()


# ── stock ───────────────────────────────────────────────────────────────────────────────────────

def _reservable(order, line):
    return (order.order_type != SalesOrderType.BLANKET and line.warehouse_id and line.item.is_stock_item
            and line.fulfilment == Fulfilment.STOCK)


def reserve_stock(order, employee=None):
    """Hold what is available for each open stock line; a shortage is simply not reserved."""
    for line in order.lines.select_related('item', 'uom', 'warehouse'):
        if not _reservable(order, line):
            continue
        needed = to_base_quantity(line.item, line.open_quantity, line.uom) - line.reserved_quantity
        available = reservation_service.available_to_promise(line.item, line.warehouse)
        quantity = min(needed, available)
        if quantity > ZERO:
            reservation_service.reserve(order.company, line, line.item, line.warehouse, quantity, employee=employee)
            line.reserved_quantity += quantity
            line.save(update_fields=['reserved_quantity'])


def release_reservations(order):
    for line in order.lines.filter(reserved_quantity__gt=0):
        reservation_service.release_for_source(line)
        line.reserved_quantity = ZERO
        line.save(update_fields=['reserved_quantity'])


def availability(order):
    rows = []
    for line in order.lines.select_related('item', 'uom', 'warehouse'):
        stock = _reservable(order, line)
        needed = to_base_quantity(line.item, line.open_quantity, line.uom) if stock else ZERO
        rows.append({
            'line': str(line.pk), 'item': line.item.name, 'warehouse': getattr(line.warehouse, 'name', None),
            'open_quantity': line.open_quantity, 'base_quantity_needed': needed,
            'reserved_quantity': line.reserved_quantity,
            'available_to_promise': (reservation_service.available_to_promise(line.item, line.warehouse)
                                     if stock else None),
            'shortage': max(ZERO, needed - line.reserved_quantity) if stock else ZERO,
            'fulfilment': line.fulfilment,
        })
    return rows


# ── hold / close / cancel ───────────────────────────────────────────────────────────────────────

def progress_status(order):
    lines = list(order.lines.all())
    if lines and all(l.open_quantity == ZERO for l in lines) and any(l.delivered_quantity for l in lines):
        return SalesOrderStatus.DELIVERED
    if any(l.delivered_quantity for l in lines):
        return SalesOrderStatus.PARTIALLY_DELIVERED
    return SalesOrderStatus.APPROVED


@transaction.atomic
def hold_order(order, employee, reason):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED):
        raise ValidationError('Only an open order can be put on hold.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the hold.')
    order.status, order.hold_reason, order.last_updated_by = SalesOrderStatus.ON_HOLD, reason.strip(), employee
    order.save(update_fields=['status', 'hold_reason', 'last_updated_by', 'last_updated_at'])
    return order


@transaction.atomic
def unhold_order(order, employee):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != SalesOrderStatus.ON_HOLD:
        raise ValidationError('This order is not on hold.')
    order.status, order.hold_reason, order.last_updated_by = progress_status(order), '', employee
    order.save(update_fields=['status', 'hold_reason', 'last_updated_by', 'last_updated_at'])
    return order


@transaction.atomic
def close_order(order, employee, reason):
    """Short-close: what is not delivered will not be; reservations are released."""
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in OPEN:
        raise ValidationError('Only an open order can be closed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for closing the order.')
    release_reservations(order)
    for line in order.lines.all():
        line.closed_quantity = line.open_quantity + line.closed_quantity
        line.save(update_fields=['closed_quantity'])
    order.status, order.close_reason, order.last_updated_by = SalesOrderStatus.CLOSED, reason.strip(), employee
    order.save(update_fields=['status', 'close_reason', 'last_updated_by', 'last_updated_at'])
    refresh_links(order)
    _end_intercompany(order, cancelled=False)
    return order


@transaction.atomic
def cancel_order(order, employee, reason):
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    if order.status in (SalesOrderStatus.CANCELLED, SalesOrderStatus.CLOSED, SalesOrderStatus.DELIVERED):
        raise ValidationError(f'A {order.get_status_display().lower()} order cannot be cancelled.')
    if order.status == SalesOrderStatus.PENDING_APPROVAL:
        raise ValidationError('The order is with its approvers; ask them to reject it instead.')
    if any(l.delivered_quantity or l.invoiced_quantity for l in order.lines.all()):
        raise ValidationError('Part of this order has been delivered or invoiced. Close it instead.')
    if order.call_offs.exclude(status=SalesOrderStatus.CANCELLED).exists():
        raise ValidationError('Call-offs have been raised against this blanket order. Close it instead.')
    if order.advances.exists():
        raise ValidationError('Unlink the advance receipts first.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling the order.')
    release_reservations(order)
    order.status, order.cancel_reason, order.last_updated_by = SalesOrderStatus.CANCELLED, reason.strip(), employee
    order.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    refresh_links(order)
    _end_intercompany(order, cancelled=True)
    return order


# ── quotation conversion and blanket call-offs ─────────────────────────────────────────────────

LIVE_FOR_LINKS = [s for s in SalesOrderStatus.values if s != SalesOrderStatus.CANCELLED]


def refresh_links(order):
    if order.quotation_id:
        refresh_quotation(order.quotation)


def refresh_quotation(quotation):
    """Recount what of each quotation line is on live orders, and the quotation's status with it."""
    lines = list(quotation.lines.all())
    for line in lines:
        ordered = (SalesOrderLine.objects.filter(quotation_line=line, sales_order__status__in=LIVE_FOR_LINKS)
                   .aggregate(q=Sum('quantity'))['q'] or ZERO)
        if ordered != line.ordered_quantity:
            line.ordered_quantity = ordered
            line.save(update_fields=['ordered_quantity'])
    if quotation.status in CONVERTIBLE or quotation.status == QuotationStatus.CONVERTED:
        if all(l.ordered_quantity >= l.quantity for l in lines):
            status = QuotationStatus.CONVERTED
        elif any(l.ordered_quantity for l in lines):
            status = QuotationStatus.PARTIALLY_CONVERTED
        else:
            status = QuotationStatus.APPROVED
        if status != quotation.status:
            quotation.status = status
            quotation.save(update_fields=['status', 'last_updated_at'])


def _header_percent(source):
    """A source document's order discount as a percentage of its pre-discount net."""
    before = sum((l.gross_amount - l.line_discount for l in source.lines.all()), ZERO)
    header = sum((l.header_discount for l in source.lines.all()), ZERO)
    return (header / before * 100).quantize(Decimal('0.001'), ROUND_HALF_UP) if before else ZERO


def _copy_line(line, quantity, **extra):
    return {'item': line.item, 'uom': line.uom, 'quantity': quantity, 'unit_price': line.unit_price,
            'price_source': line.price_source, 'price_list_id': line.price_list_id,
            'discount_percent': line.discount_percent,
            'discount_amount': (line.discount_amount * quantity / line.quantity).quantize(Decimal('0.01'))
            if line.discount_amount else ZERO,
            'tax_code': line.tax_code, 'description': line.description, **extra}


def _pick(lines_by_id, selections, remaining, label):
    """[(line, quantity)] from ``selections`` [{line, quantity}], default everything remaining."""
    if not selections:
        picked = [(line, remaining(line)) for line in lines_by_id.values() if remaining(line) > ZERO]
    else:
        picked = []
        for sel in selections:
            line = lines_by_id.get(str(sel.get('line')))
            if line is None:
                raise ValidationError(f'A selected line is not on this {label}.')
            quantity = Decimal(str(sel.get('quantity') or remaining(line)))
            if quantity <= ZERO or quantity > remaining(line):
                raise ValidationError(f'{line.item.name}: only {remaining(line)} is left to order.')
            picked.append((line, quantity))
    if not picked:
        raise ValidationError(f'Nothing is left to order on this {label}.')
    return picked


@transaction.atomic
def create_from_quotation(quotation, employee, selections=None, header=None):
    from sales.quotation.models import Quotation
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)
    if quotation.status not in CONVERTIBLE:
        raise ValidationError(f'Only an approved quotation can be ordered; this one is '
                              f'{quotation.get_status_display().lower()}.')
    if quotation.is_expired:
        raise ValidationError(f'Quotation {quotation.display_no} expired on {quotation.valid_until}. Revise it.')
    picked = _pick({str(l.pk): l for l in quotation.lines.select_related('item', 'uom', 'tax_code')},
                   selections, lambda l: l.remaining_quantity, 'quotation')
    header = dict(header or {})
    order = SalesOrder(
        company=quotation.company, quotation=quotation, order_type=header.pop('order_type', SalesOrderType.STANDARD),
        warehouse=header.pop('warehouse', None), requested_date=header.pop('requested_date', None))
    data = {f: getattr(quotation, f) for f in (
        'customer', 'currency', 'exchange_rate', 'price_list', 'payment_term', 'salesperson', 'ship_to', 'project',
        'customer_reference', 'notes', 'terms')}
    data.update(document_date=timezone.localdate(), header_discount_percent=_header_percent(quotation),
                header_discount_amount=ZERO)
    data.update(header)
    data['lines'] = [_copy_line(line, quantity, quotation_line=line, warehouse=order.warehouse)
                     for line, quantity in picked]
    _validate_type_from(order, data)
    # The approved quotation already carried these discounts through its own approval.
    write_document(order, data, employee, True, LINE_FIELDS)
    refresh_quotation(quotation)
    return order


def _validate_type_from(order, data):
    order.customer, order.project, order.document_date = data['customer'], data.get('project'), data['document_date']
    _validate_type(order)


def _blanket_left(line):
    """Blanket quantity not on live call-offs; negative when the call-offs overdraw it."""
    called = (line.call_off_lines.exclude(sales_order__status=SalesOrderStatus.CANCELLED)
              .aggregate(q=Sum('quantity'))['q'] or ZERO)
    return line.quantity - line.closed_quantity - called


def blanket_remaining(line):
    return max(ZERO, _blanket_left(line))


def _check_call_off(order):
    blanket = order.blanket_order
    if blanket.status not in OPEN or blanket.status == SalesOrderStatus.ON_HOLD:
        raise ValidationError(f'Blanket order {blanket.order_no} is not open for call-offs.')
    if blanket.valid_until and order.document_date > blanket.valid_until:
        raise ValidationError(f'Blanket order {blanket.order_no} ended on {blanket.valid_until}.')
    for line in order.lines.select_related('blanket_line'):
        if line.blanket_line_id and _blanket_left(line.blanket_line) < ZERO:
            raise ValidationError(f'{line.item.name} exceeds what is left on the blanket order.')


@transaction.atomic
def create_call_off(blanket, employee, selections=None, header=None):
    blanket = SalesOrder.objects.select_for_update().get(pk=blanket.pk)
    if blanket.order_type != SalesOrderType.BLANKET:
        raise ValidationError('Call-offs are drawn from blanket orders only.')
    if blanket.status not in (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED):
        raise ValidationError(f'Blanket order {blanket.order_no} is not open for call-offs.')
    if blanket.valid_until and timezone.localdate() > blanket.valid_until:
        raise ValidationError(f'Blanket order {blanket.order_no} ended on {blanket.valid_until}.')
    picked = _pick({str(l.pk): l for l in blanket.lines.select_related('item', 'uom', 'tax_code')},
                   selections, blanket_remaining, 'blanket order')
    header = dict(header or {})
    order = SalesOrder(company=blanket.company, blanket_order=blanket, order_type=SalesOrderType.STANDARD,
                       warehouse=header.pop('warehouse', blanket.warehouse),
                       requested_date=header.pop('requested_date', None))
    data = {f: getattr(blanket, f) for f in (
        'customer', 'currency', 'exchange_rate', 'price_list', 'payment_term', 'salesperson', 'ship_to', 'project',
        'customer_reference', 'terms')}
    data.update(document_date=timezone.localdate(), header_discount_percent=_header_percent(blanket),
                header_discount_amount=ZERO)
    data.update(header)
    data['lines'] = [_copy_line(line, quantity, blanket_line=line, warehouse=line.warehouse or order.warehouse)
                     for line, quantity in picked]
    _validate_type_from(order, data)
    write_document(order, data, employee, True, LINE_FIELDS)
    return order


# ── advances and proforma (O-03) ───────────────────────────────────────────────────────────────

ADVANCE_RECEIPT_STATUSES = ('APPROVED', 'POSTED')


def receipt_available(receipt, exclude_order=None):
    """What of an advance receipt is not yet allocated or set aside for an order."""
    linked = SalesOrderAdvance.objects.filter(receipt=receipt)
    if exclude_order is not None:
        linked = linked.exclude(sales_order=exclude_order)
    set_aside = sum((a.amount - a.adjusted_amount for a in linked), ZERO)
    return receipt.unapplied_amount - set_aside


@transaction.atomic
def link_advance(order, receipt, amount, employee):
    from customer_management.utils.customer_ledger import customer_entity
    if order.status in (SalesOrderStatus.CANCELLED, SalesOrderStatus.CLOSED):
        raise ValidationError('Advances cannot be linked to a closed or cancelled order.')
    if order.order_type == SalesOrderType.INTERNAL_PROJECT:
        raise ValidationError('An own-project supply order is not invoiced, so it takes no advance.')
    if receipt.company_id != order.company_id:
        raise ValidationError('The receipt belongs to another company.')
    if receipt.receipt_type != 'ADVANCE':
        raise ValidationError(f'{receipt.receipt_no} is not an advance receipt.')
    if receipt.status not in ADVANCE_RECEIPT_STATUSES:
        raise ValidationError(f'{receipt.receipt_no} is {receipt.get_status_display().lower()}; '
                              f'only an approved or posted receipt can be linked.')
    entity = customer_entity(order.customer, create=False)
    if entity is None or receipt.payer_subsidiary_entity_id != entity.pk:
        raise ValidationError(f'{receipt.receipt_no} was not received from {order.customer.customer_name}.')
    amount = Decimal(str(amount or receipt_available(receipt, order)))
    available = receipt_available(receipt, order)
    if amount <= ZERO or amount > available:
        raise ValidationError(f'Only {available:,.2f} of {receipt.receipt_no} is free to link.')
    link, _ = SalesOrderAdvance.objects.update_or_create(
        sales_order=order, receipt=receipt, defaults={'amount': amount, 'linked_by': employee})
    return link


@transaction.atomic
def unlink_advance(order, link_id):
    link = SalesOrderAdvance.objects.filter(sales_order=order, pk=link_id).first()
    if link is None:
        raise ValidationError('That advance is not linked to this order.')
    if link.adjusted_amount:
        raise ValidationError('Part of this advance has been adjusted against an invoice.')
    link.delete()


def advance_summary(order):
    linked = sum((a.amount for a in order.advances.all()), ZERO)
    requested = (order.grand_total * order.advance_percent / 100).quantize(Decimal('0.01'), ROUND_HALF_UP)
    return {'requested': requested, 'linked': linked, 'still_due': max(ZERO, requested - linked),
            'adjusted': sum((a.adjusted_amount for a in order.advances.all()), ZERO)}


def proforma(order):
    """The data a proforma invoice prints: the order, its lines, VAT, and the advance asked for."""
    if order.order_type == SalesOrderType.INTERNAL_PROJECT:
        raise ValidationError('An own-project supply order has no proforma.')
    customer = order.customer
    billing = customer.addresses.filter(address_type='BILLING').order_by('-is_default').first()
    return {
        'company': order.company.company_name, 'order_no': order.order_no, 'date': order.document_date,
        'customer': {'name': customer.customer_name, 'code': customer.customer_code, 'bin': customer.bin_no,
                     'tin': customer.tin_no, 'address': billing.address_line if billing else ''},
        'ship_to': str(order.ship_to) if order.ship_to else '',
        'currency': getattr(order.currency, 'code', None), 'payment_term': getattr(order.payment_term, 'name', None),
        'lines': [{'line_no': l.line_no, 'description': l.description, 'quantity': l.quantity,
                   'uom': l.uom.symbol, 'unit_price': l.unit_price, 'discount': l.line_discount + l.header_discount,
                   'net': l.net_amount, 'vat_rate': l.tax_rate, 'vat': l.tax_amount, 'total': l.line_total}
                  for l in order.lines.select_related('uom')],
        'totals': {'gross': order.gross_amount, 'discount': order.discount_amount, 'net': order.net_amount,
                   'vat': order.tax_amount, 'total': order.grand_total},
        'advance': advance_summary(order), 'terms': order.terms,
    }


# ── credit exposure and Customer 360 ───────────────────────────────────────────────────────────

CREDIT_STATUSES = (SalesOrderStatus.PENDING_APPROVAL,) + OPEN


def open_order_value(customer, exclude=None):
    """Base-currency value of what open orders have not yet delivered or invoiced."""
    orders = (SalesOrder.objects.filter(customer=customer, status__in=CREDIT_STATUSES)
              .exclude(order_type__in=(SalesOrderType.INTERNAL_PROJECT, SalesOrderType.BLANKET)))
    if exclude is not None and isinstance(exclude, SalesOrder):
        orders = orders.exclude(pk=exclude.pk)
    total = ZERO
    for line in SalesOrderLine.objects.filter(sales_order__in=orders).select_related('sales_order'):
        if line.quantity:
            total += line.line_total * line.uninvoiced_quantity / line.quantity * line.sales_order.exchange_rate
    return total.quantize(Decimal('0.01'), ROUND_HALF_UP)


def customer_orders(customer):
    rows = SalesOrder.objects.filter(customer=customer).order_by('-document_date', '-created_at')[:10]
    return [{'id': str(o.pk), 'order_no': o.order_no, 'type': o.get_order_type_display(), 'date': o.document_date,
             'total': o.grand_total, 'status': o.status} for o in rows]
