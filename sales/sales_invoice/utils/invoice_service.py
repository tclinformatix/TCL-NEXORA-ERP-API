"""
Sales invoice lifecycle (O-05).

    create_from_deliveries   one delivery or several (consolidated), at the order's prices
    create_from_order        chosen order lines (services / ON_ORDER policy) or a milestone percentage
    save_direct              a direct (walk-in) invoice priced like any sales document
    update_header            notes, terms, references, date while the invoice is editable
    submit_invoice           FX + due date, credit check for direct invoices, signatory chain
    approve (handler)        voucher → invoiced quantities → linked order advances applied
    reverse_invoice          voucher undone, quantities rolled back (refused once anything is settled)
    cancel_invoice / delete

Quantities are only moved on approval. Until then, what pending invoices hold is subtracted when
working out what may still be invoiced, so two drafts can never bill the same goods.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from sales.common.document_service import validate_header, write_document
from sales.delivery.models import SHIPPED, Delivery, DeliveryLine
from sales.sales_invoice.models import (
    EDITABLE, PENDING, InvoiceSource, InvoiceStatus, PaymentStatus, SalesInvoice, SalesInvoiceLine,
)
from sales.sales_order.models import SalesOrder, SalesOrderLine, SalesOrderStatus, SalesOrderType
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

ZERO = Decimal('0')
CENT = Decimal('0.01')
QTY = Decimal('0.001')
LINE_FIELDS = ('sales_order_line', 'delivery_line')
HEADER_FIELDS = ('document_date', 'customer_reference', 'notes', 'terms', 'vat_challan_no', 'payment_term',
                 'salesperson', 'exchange_rate')
INVOICEABLE_ORDER = (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED, SalesOrderStatus.DELIVERED,
                     SalesOrderStatus.ON_HOLD, SalesOrderStatus.CLOSED)


def _d(value):
    return Decimal(str(value if value not in (None, '') else 0))


# ── what may still be invoiced ──────────────────────────────────────────────────────────────────

def _pending(filter_kwargs, exclude=None):
    qs = SalesInvoiceLine.objects.filter(invoice__status__in=PENDING, **filter_kwargs)
    if exclude is not None:
        qs = qs.exclude(invoice=exclude)
    return qs.aggregate(t=Sum('quantity'))['t'] or ZERO


def order_line_left(line, exclude=None):
    """Order quantity not yet invoiced or on a pending invoice."""
    return max(ZERO, line.quantity - line.closed_quantity - line.invoiced_quantity
               - _pending({'sales_order_line': line}, exclude))


def returned_unbilled(line):
    """Delivered goods taken back before they were invoiced (on a live return): never billable."""
    from sales.sales_return.models import ReturnStatus, SalesReturnLine
    return (SalesReturnLine.objects.filter(delivery_line=line, invoice_line__isnull=True,
                                           sales_return__status__in=(ReturnStatus.DRAFT, ReturnStatus.RECEIVED))
            .aggregate(t=Sum('quantity'))['t'] or ZERO)


def delivery_line_left(line, exclude=None):
    left = (line.quantity - line.invoiced_quantity - returned_unbilled(line)
            - _pending({'delivery_line': line}, exclude))
    return max(ZERO, min(left, order_line_left(line.sales_order_line, exclude)))


def _invoice_policy(company):
    from sales.sales_setup.models import InvoicePolicy, SalesAccountingConfig
    config = SalesAccountingConfig.objects.filter(company=company).first()
    return config.invoice_policy if config else InvoicePolicy.ON_DELIVERY


def _order_line_ceiling(line, exclude=None):
    """ON_DELIVERY policy: goods lines may be billed only as far as they were delivered."""
    from sales.sales_setup.models import InvoicePolicy
    left = order_line_left(line, exclude)
    if line.item.is_stock_item and _invoice_policy(line.sales_order.company) == InvoicePolicy.ON_DELIVERY:
        delivered_left = line.delivered_quantity - line.invoiced_quantity - _pending({'sales_order_line': line},
                                                                                      exclude)
        left = min(left, max(ZERO, delivered_left))
    return left


def invoiceable_deliveries(company, customer=None):
    """Shipped deliveries with something left to bill (own-project supply is never billed)."""
    qs = (Delivery.objects.filter(company=company, status__in=SHIPPED)
          .exclude(sales_order__order_type=SalesOrderType.INTERNAL_PROJECT)
          .select_related('sales_order', 'customer'))
    if customer is not None:
        qs = qs.filter(customer=customer)
    rows = []
    for delivery in qs.order_by('delivery_date', 'created_at'):
        left = [l for l in delivery.lines.select_related('sales_order_line') if delivery_line_left(l) > ZERO]
        if left:
            rows.append({'id': str(delivery.pk), 'delivery_no': delivery.delivery_no,
                         'delivery_date': delivery.delivery_date, 'order_no': delivery.sales_order.order_no,
                         'customer': str(delivery.customer_id), 'customer_name': delivery.customer.customer_name,
                         'ship_to': str(delivery.ship_to_id or ''), 'lines': len(left)})
    return rows


def invoiceable_order_lines(order):
    return [{'id': str(l.pk), 'line_no': l.line_no, 'item_name': l.item.name, 'uom_symbol': l.uom.symbol,
             'quantity': l.quantity, 'invoiced': l.invoiced_quantity, 'delivered': l.delivered_quantity,
             'is_stock_item': l.item.is_stock_item, 'left': _order_line_ceiling(l)}
            for l in order.lines.select_related('item', 'uom', 'sales_order')]


# ── building lines from order lines ─────────────────────────────────────────────────────────────

def _billed_so_far(so_line, exclude=None):
    lines = SalesInvoiceLine.objects.filter(sales_order_line=so_line).exclude(
        invoice__status__in=(InvoiceStatus.CANCELLED, InvoiceStatus.REVERSED))
    if exclude is not None:
        lines = lines.exclude(invoice=exclude)
    agg = lines.aggregate(q=Sum('quantity'), disc=Sum('line_discount'), hdisc=Sum('header_discount'))
    return agg['q'] or ZERO, (agg['disc'] or ZERO) + (agg['hdisc'] or ZERO)


def _row(so_line, quantity, invoice=None, **links):
    """A line at the order's price and VAT, its discount pro-rated (the last bill takes the rest)."""
    if quantity <= ZERO:
        raise ValidationError(f'{so_line.item.name}: enter a quantity above zero.')
    total_discount = so_line.line_discount + so_line.header_discount
    billed_qty, billed_discount = _billed_so_far(so_line, invoice)
    if billed_qty + quantity >= so_line.quantity - so_line.closed_quantity:
        discount = total_discount - billed_discount
    else:
        discount = (total_discount * quantity / so_line.quantity).quantize(CENT, ROUND_HALF_UP)
    return {'item': so_line.item, 'uom': so_line.uom, 'quantity': quantity, 'unit_price': so_line.unit_price,
            'price_source': so_line.price_source, 'price_list_id': so_line.price_list_id,
            'discount_percent': ZERO, 'discount_amount': max(ZERO, discount), 'tax_code': so_line.tax_code,
            'description': so_line.description, 'sales_order_line': so_line, **links}


def _header_from_order(invoice, order):
    for field in ('currency', 'exchange_rate', 'payment_term', 'salesperson', 'ship_to', 'project',
                  'customer_reference', 'terms'):
        setattr(invoice, field, getattr(order, field))


def _check_customer_order(order, customer=None):
    if order.order_type == SalesOrderType.INTERNAL_PROJECT:
        raise ValidationError('An own-project supply is moved at cost and is never invoiced.')
    if order.order_type == SalesOrderType.BLANKET:
        raise ValidationError('A blanket order is invoiced through its call-off orders.')
    if order.status not in INVOICEABLE_ORDER:
        raise ValidationError(f'Sales order {order.order_no} is {order.get_status_display().lower()}; '
                              'it cannot be invoiced.')
    if customer is not None and order.customer_id != customer.pk:
        raise ValidationError('Every delivery on one invoice must be for the same customer.')


def _save_lines(invoice, rows, employee):
    """Header discount stays zero: order discounts arrive pro-rated on each line."""
    invoice.header_discount_percent = ZERO
    invoice.header_discount_amount = ZERO
    return write_document(invoice, {'lines': rows}, employee, True, LINE_FIELDS)


# ── create ──────────────────────────────────────────────────────────────────────────────────────

def _new_invoice(company, customer, employee, source, header):
    return SalesInvoice(company=company, customer=customer, source=source,
                        document_date=header.get('document_date') or timezone.localdate(),
                        created_by=employee, last_updated_by=employee)


def _apply_header(invoice, header):
    for field in HEADER_FIELDS:
        if field in header and header[field] is not None:
            setattr(invoice, field, header[field])


@transaction.atomic
def create_from_deliveries(deliveries, employee, header=None, selections=None):
    """``selections`` [{delivery_line, quantity}] narrows quantities; default bills all that is left."""
    header = header or {}
    deliveries = list(Delivery.objects.select_for_update().filter(pk__in=[d.pk for d in deliveries])
                      .select_related('sales_order', 'customer').order_by('delivery_date', 'created_at'))
    if not deliveries:
        raise ValidationError('Choose at least one delivery to invoice.')
    first = deliveries[0]
    for delivery in deliveries:
        if delivery.company_id != first.company_id:
            raise ValidationError('Deliveries of different companies cannot share an invoice.')
        if delivery.status not in SHIPPED:
            raise ValidationError(f'{delivery.delivery_no} has not been dispatched.')
        _check_customer_order(delivery.sales_order, first.customer)
        if delivery.sales_order.currency_id != first.sales_order.currency_id:
            raise ValidationError('Deliveries in different currencies need separate invoices.')
        if delivery.ship_to_id != first.ship_to_id:
            raise ValidationError('Deliveries to different sites need separate invoices.')
    wanted = {str(s['delivery_line']): _d(s['quantity']) for s in selections or []}
    source = InvoiceSource.DELIVERY if len(deliveries) == 1 else InvoiceSource.CONSOLIDATED
    invoice = _new_invoice(first.company, first.customer, employee, source, header)
    orders = {d.sales_order_id for d in deliveries}
    _header_from_order(invoice, first.sales_order)
    invoice.ship_to = first.ship_to or first.sales_order.ship_to
    invoice.sales_order = first.sales_order if len(orders) == 1 else None
    _apply_header(invoice, header)
    validate_header(invoice)
    invoice.save()
    rows = []
    for delivery in deliveries:
        for line in delivery.lines.select_related('sales_order_line__item', 'sales_order_line__uom'):
            left = delivery_line_left(line)
            quantity = wanted.get(str(line.pk), left) if wanted else left
            if wanted and str(line.pk) not in wanted:
                continue
            if quantity > left:
                raise ValidationError(f'{line.item.name} on {delivery.delivery_no}: only {left:,.3f} is left '
                                      'to invoice.')
            if quantity > ZERO:
                rows.append(_row(line.sales_order_line, quantity, delivery_line=line))
    if not rows:
        raise ValidationError('Nothing is left to invoice on the chosen deliveries.')
    _save_lines(invoice, rows, employee)
    invoice.deliveries.set(deliveries)
    return invoice


@transaction.atomic
def create_from_order(order, employee, header=None, selections=None, percent=None):
    """Bill chosen order lines, or ``percent`` of every line (milestone billing)."""
    header = header or {}
    order = SalesOrder.objects.select_for_update().get(pk=order.pk)
    _check_customer_order(order)
    source = InvoiceSource.MILESTONE if percent not in (None, '') else InvoiceSource.ORDER
    invoice = _new_invoice(order.company, order.customer, employee, source, header)
    _header_from_order(invoice, order)
    invoice.sales_order = order
    rows = []
    if source == InvoiceSource.MILESTONE:
        percent = _d(percent)
        if not ZERO < percent <= 100:
            raise ValidationError({'percent': 'Enter a percentage between 0 and 100.'})
        invoice.milestone_percent = percent
        for line in order.lines.select_related('item', 'uom', 'sales_order'):
            quantity = min((line.quantity * percent / 100).quantize(QTY, ROUND_HALF_UP), _order_line_ceiling(line))
            if quantity > ZERO:
                rows.append(_row(line, quantity))
    else:
        if not selections:
            raise ValidationError('Choose at least one order line and quantity to invoice.')
        for selection in selections:
            line = order.lines.select_related('item', 'uom', 'sales_order').filter(pk=selection.get('line')).first()
            if line is None:
                raise ValidationError('A selected line is not on this sales order.')
            quantity, ceiling = _d(selection.get('quantity')), _order_line_ceiling(line)
            if quantity > ceiling:
                hint = ' (goods are billed as they are delivered)' if line.item.is_stock_item else ''
                raise ValidationError(f'{line.item.name}: only {ceiling:,.3f} can be invoiced{hint}.')
            rows.append(_row(line, quantity))
    if not rows:
        raise ValidationError('Nothing on this order is left to invoice.')
    _apply_header(invoice, header)
    validate_header(invoice)
    invoice.save()
    _save_lines(invoice, rows, employee)
    return invoice


def save_direct(invoice, data, employee, can_override_discount=False):
    """Create or edit a direct (walk-in) invoice. Goods lines need the warehouse they leave from."""
    if not (invoice._state.adding or invoice.is_editable):
        raise ValidationError(f'A {invoice.get_status_display().lower()} invoice cannot be changed.')
    if not invoice._state.adding and invoice.source != InvoiceSource.DIRECT:
        return update_header(invoice, data, employee)
    invoice.source = InvoiceSource.DIRECT
    if 'warehouse' in data:
        invoice.warehouse = data.pop('warehouse')
    data.setdefault('document_date', invoice.document_date or timezone.localdate())
    if invoice.customer_id is None and data.get('customer') is None:
        raise ValidationError({'customer': 'Choose the customer.'})
    if 'vat_challan_no' in data:
        invoice.vat_challan_no = data.pop('vat_challan_no') or ''
    write_document(invoice, data, employee, can_override_discount)
    if invoice.lines.filter(item__is_stock_item=True).exists():
        from sales.sales_order.utils.sales_order_service import company_warehouses
        if invoice.warehouse is None:
            raise ValidationError({'warehouse': 'Goods are on this invoice: choose the warehouse they leave from.'})
        if not company_warehouses(invoice.company).filter(pk=invoice.warehouse_id).exists():
            raise ValidationError({'warehouse': 'The warehouse belongs to another company.'})
    return invoice


def update_header(invoice, data, employee):
    if invoice.status not in EDITABLE:
        raise ValidationError(f'A {invoice.get_status_display().lower()} invoice cannot be changed.')
    _apply_header(invoice, data)
    invoice.last_updated_by = employee
    validate_header(invoice)
    invoice.save()
    return invoice


# ── submit / approve / reject ───────────────────────────────────────────────────────────────────

def _recheck_quantities(invoice):
    for line in invoice.lines.select_related('item', 'sales_order_line__sales_order', 'delivery_line'):
        if line.delivery_line_id:
            left = delivery_line_left(line.delivery_line, exclude=invoice)
        elif line.sales_order_line_id:
            left = _order_line_ceiling(line.sales_order_line, exclude=invoice)
        else:
            continue
        if line.quantity > left:
            raise ValidationError(f'{line.item.name}: only {left:,.3f} is still to invoice; '
                                  'another invoice has billed part of it.')


def _credit_gate(invoice, can_override_credit):
    """Order-based invoices were credit-checked with their order; a direct invoice is checked now."""
    from customer_management.utils.credit_service import check_credit
    if invoice.source != InvoiceSource.DIRECT:
        return
    decision = check_credit(invoice.customer, invoice.base_total, exclude=invoice)
    if not decision.allowed and not can_override_credit:
        raise ValidationError(f'Credit blocked: {decision.message}')


@transaction.atomic
def submit_invoice(invoice, employee, can_override_credit=False):
    from customer_management.utils.payment_terms import final_due_date
    from sales.common.fx import rate_on
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status not in EDITABLE:
        raise ValidationError(f'Invoice {invoice.invoice_no} is {invoice.get_status_display().lower()}.')
    if not invoice.lines.exists():
        raise ValidationError('Add at least one line.')
    _recheck_quantities(invoice)
    from accounting.intercompany.utils.intercompany_service import validate_invoice
    validate_invoice(invoice)
    if invoice.currency_id and invoice.exchange_rate == Decimal('1'):
        invoice.exchange_rate = rate_on(invoice.company, invoice.currency, invoice.document_date)
    invoice.due_date = final_due_date(invoice.payment_term, invoice.document_date)
    _credit_gate(invoice, can_override_credit)
    resubmit = invoice.status == InvoiceStatus.REJECTED
    invoice.status, invoice.rejection_reason, invoice.last_updated_by = InvoiceStatus.PENDING_APPROVAL, '', employee
    invoice.save(update_fields=['status', 'rejection_reason', 'exchange_rate', 'due_date', 'last_updated_by',
                                'last_updated_at'])
    verb = 'resubmitted' if resubmit else 'submitted'
    submit_for_signatory(invoice, employee, f'Sales invoice {invoice.invoice_no} {verb}',
                         f'{invoice.customer.customer_name} — {invoice.grand_total:,.2f}')
    return invoice


def _direct_fulfilment(invoice, approver):
    """A direct invoice with goods: an order is raised and delivered for them, so stock and COGS move."""
    from sales.delivery.utils import delivery_service
    from sales.sales_order.utils import sales_order_service as order_service
    goods = list(invoice.lines.filter(item__is_stock_item=True).select_related('item', 'uom'))
    if not goods:
        return
    order = SalesOrder(company=invoice.company, customer=invoice.customer, document_date=invoice.document_date,
                       order_type=SalesOrderType.STANDARD, warehouse=invoice.warehouse,
                       customer_reference=invoice.invoice_no, notes=f'Raised for direct invoice {invoice.invoice_no}')
    rows = [{'item': l.item, 'uom': l.uom, 'quantity': l.quantity, 'unit_price': l.unit_price,
             'discount_amount': l.line_discount + l.header_discount, 'discount_percent': ZERO,
             'tax_code': l.tax_code, 'description': l.description, 'warehouse': invoice.warehouse} for l in goods]
    for field in ('currency', 'exchange_rate', 'payment_term', 'salesperson', 'ship_to', 'project'):
        setattr(order, field, getattr(invoice, field))
    write_document(order, {'lines': rows}, approver, True, order_service.LINE_FIELDS)
    SalesOrder.objects.filter(pk=order.pk).update(status=SalesOrderStatus.PENDING_APPROVAL)
    order.refresh_from_db()
    order_service.approve_sales_order(order, approver)
    order_lines = list(order.lines.order_by('line_no'))
    delivery = delivery_service.create_from_order(
        order, approver, [{'line': l.pk, 'quantity': l.quantity} for l in order_lines],
        {'warehouse': invoice.warehouse, 'delivery_date': invoice.document_date,
         'notes': f'Counter sale {invoice.invoice_no}'})
    delivery = delivery_service.dispatch(delivery, approver, can_override_credit=True)
    for inv_line, so_line, d_line in zip(goods, order_lines, delivery.lines.order_by('line_no')):
        SalesInvoiceLine.objects.filter(pk=inv_line.pk).update(sales_order_line=so_line, delivery_line=d_line)
    SalesInvoice.objects.filter(pk=invoice.pk).update(sales_order=order)
    invoice.deliveries.add(delivery)


def _post_voucher(invoice, approver):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from customer_management.utils.customer_ledger import customer_entity
    from sales.common.document_voucher import line_entries
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(invoice.company)
    entries, credits = line_entries(invoice, accounts, invoice.invoice_no)
    entries.insert(0, {'account': accounts.receivable(invoice.customer), 'debit': credits,
                       'subsidiary_entity': customer_entity(invoice.customer),
                       'description': f'Invoice {invoice.invoice_no} — {invoice.customer.customer_name}'})
    return build_system_voucher(
        company=invoice.company, journal=accounts.journal(), date=invoice.document_date, source='SALES_INVOICE',
        document=invoice, lines=entries, cost_center=accounts.cost_center(),
        narration=f'Sales invoice {invoice.invoice_no} to {invoice.customer.customer_name}',
        reference=invoice.customer_reference or invoice.invoice_no, employee=approver)


def _move_quantities(invoice, sign):
    orders = set()
    for line in invoice.lines.all():
        if line.sales_order_line_id:
            so_line = SalesOrderLine.objects.select_for_update().get(pk=line.sales_order_line_id)
            so_line.invoiced_quantity = max(ZERO, so_line.invoiced_quantity + sign * line.quantity)
            so_line.save(update_fields=['invoiced_quantity'])
            orders.add(so_line.sales_order_id)
        if line.delivery_line_id:
            d_line = DeliveryLine.objects.select_for_update().get(pk=line.delivery_line_id)
            d_line.invoiced_quantity = max(ZERO, d_line.invoiced_quantity + sign * line.quantity)
            d_line.save(update_fields=['invoiced_quantity'])
    for order in SalesOrder.objects.select_for_update().filter(pk__in=orders):
        billed = SalesInvoiceLine.objects.filter(
            sales_order_line__sales_order=order, invoice__status=InvoiceStatus.POSTED)
        order.invoiced_amount = sum((l.line_total for l in billed), ZERO)
        order.save(update_fields=['invoiced_amount', 'last_updated_at'])


@transaction.atomic
def approve_invoice(invoice, approver=None):
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status != InvoiceStatus.PENDING_APPROVAL:
        raise ValidationError(f'Invoice {invoice.invoice_no} is not pending approval.')
    approver = approver or invoice.last_updated_by
    if invoice.source == InvoiceSource.DIRECT:
        _direct_fulfilment(invoice, approver)
        invoice.refresh_from_db()
    invoice.journal_entry = _post_voucher(invoice, approver)
    invoice.status, invoice.approved_by, invoice.approved_at = InvoiceStatus.POSTED, approver, timezone.now()
    invoice.save(update_fields=['journal_entry', 'status', 'approved_by', 'approved_at', 'last_updated_at'])
    _move_quantities(invoice, 1)
    from sales.revenue.utils.deferred_service import create_schedules
    create_schedules(invoice)
    from sales.receivables.utils.settlement_service import apply_order_advances
    apply_order_advances(invoice, approver)
    from accounting.intercompany.utils.intercompany_service import on_invoice_posted
    on_invoice_posted(invoice)
    return invoice


class SalesInvoiceApprovalHandler:

    @staticmethod
    def post_approval_logic(task_object_id):
        invoice = SalesInvoice.objects.get(pk=task_object_id)
        approve_invoice(invoice, final_approver(invoice))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        invoice = SalesInvoice.objects.select_for_update().get(pk=task_object_id)
        if invoice.status != InvoiceStatus.PENDING_APPROVAL:
            raise ValidationError(f'Invoice {invoice.invoice_no} is not pending approval.')
        rejected_by, reason = rejection_of(invoice)
        invoice.status, invoice.rejection_reason = InvoiceStatus.REJECTED, reason
        invoice.last_updated_by = rejected_by or invoice.last_updated_by
        invoice.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return SalesInvoice.objects.get(pk=task_object_id).status.lower()


# ── reverse / cancel ────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def reverse_invoice(invoice, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status != InvoiceStatus.POSTED:
        raise ValidationError('Only a posted invoice can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    if invoice.settled_amount > ZERO:
        raise ValidationError('Receipts, advances or certificates are set against this invoice. '
                              'Unallocate them first.')
    _check_no_live_adjustments(invoice)
    from sales.revenue.utils.deferred_service import cancel_schedules, check_reversible
    check_reversible(invoice)
    cancel_schedules(invoice)
    reverse_or_void_voucher(invoice.journal_entry, timezone.localdate(),
                            f'Reversal of sales invoice {invoice.invoice_no}: {reason}', employee=employee)
    invoice.status, invoice.reverse_reason, invoice.last_updated_by = InvoiceStatus.REVERSED, reason.strip(), employee
    invoice.save(update_fields=['status', 'reverse_reason', 'last_updated_by', 'last_updated_at'])
    _move_quantities(invoice, -1)   # after the status change: invoiced_amount sums POSTED invoices only
    if invoice.source == InvoiceSource.DIRECT and invoice.sales_order_id:
        _undo_direct_fulfilment(invoice, employee, reason)
    from accounting.intercompany.utils.intercompany_service import on_invoice_reversed
    on_invoice_reversed(invoice)
    return invoice


def _check_no_live_adjustments(invoice):
    from sales.sales_return.models import NOTE_DEAD, ReturnStatus
    notes = [n.note_no for n in invoice.credit_notes.exclude(status__in=NOTE_DEAD)]
    notes += [n.note_no for n in invoice.debit_notes.exclude(status__in=NOTE_DEAD)]
    notes += [r.return_no for r in invoice.returns.filter(status__in=(ReturnStatus.DRAFT, ReturnStatus.RECEIVED))]
    if notes:
        raise ValidationError(f'{", ".join(notes)} {"is" if len(notes) == 1 else "are"} raised against this '
                              'invoice. Reverse or cancel them first.')


def _undo_direct_fulfilment(invoice, employee, reason):
    from sales.delivery.utils import delivery_service
    from sales.sales_order.utils import sales_order_service as order_service
    for delivery in invoice.deliveries.filter(status__in=SHIPPED):
        delivery_service.reverse(delivery, employee, f'Invoice {invoice.invoice_no} reversed: {reason}')
    order_service.cancel_order(SalesOrder.objects.get(pk=invoice.sales_order_id), employee,
                               f'Direct invoice {invoice.invoice_no} reversed')


@transaction.atomic
def cancel_invoice(invoice, employee, reason=''):
    invoice = SalesInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status not in EDITABLE:
        raise ValidationError('Only a draft or rejected invoice can be cancelled; reverse a posted one.')
    invoice.status, invoice.cancel_reason, invoice.last_updated_by = InvoiceStatus.CANCELLED, reason or '', employee
    invoice.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return invoice


# ── settlement status, print, exposure, Customer 360 ────────────────────────────────────────────

def refresh_payment(invoice, settled):
    invoice.settled_amount = settled
    if settled <= ZERO:
        invoice.payment_status = PaymentStatus.UNPAID
    elif settled >= invoice.grand_total:
        invoice.payment_status = PaymentStatus.PAID
    else:
        invoice.payment_status = PaymentStatus.PARTIAL
    invoice.save(update_fields=['settled_amount', 'payment_status', 'last_updated_at'])
    return invoice


def mushak(invoice):
    """Mushak-6.3 (tax invoice) data. Printing is done by the frontend; the server PDF comes in Phase 8."""
    from sales.sales_setup.models import SalesAccountingConfig
    company = invoice.company
    config = SalesAccountingConfig.objects.filter(company=company).first()
    address = ', '.join(p for p in (company.address_line1, company.address_line2, company.city) if p)
    customer = invoice.customer
    billing = customer.addresses.filter(address_type='BILLING').order_by('-is_default').first()
    deliveries = list(invoice.deliveries.order_by('delivery_date'))
    vehicle = ', '.join(sorted({d.vehicle_no for d in deliveries if d.vehicle_no}))
    return {
        'form': 'Mushak-6.3',
        'seller': {'name': company.company_legal_name or company.company_name,
                   'bin': getattr(config, 'vat_registration_no', '') or '',
                   'address': getattr(config, 'vat_registered_address', '') or address},
        'buyer': {'name': customer.customer_name, 'bin': customer.bin_no, 'tin': customer.tin_no,
                  'address': billing.address_line if billing else ''},
        'invoice_no': invoice.invoice_no, 'challan_no': invoice.vat_challan_no or invoice.invoice_no,
        'issue_date': invoice.document_date, 'issue_time': invoice.approved_at,
        'delivery_destination': str(invoice.ship_to) if invoice.ship_to_id else '',
        'vehicle_no': vehicle, 'currency': getattr(invoice.currency, 'code', None),
        'exchange_rate': invoice.exchange_rate, 'status': invoice.status,
        'lines': [{'line_no': l.line_no, 'description': l.description, 'uom': l.uom.symbol, 'quantity': l.quantity,
                   'unit_price': l.unit_price, 'value': l.gross_amount,
                   'discount': l.line_discount + l.header_discount, 'taxable_value': l.net_amount,
                   'vat_rate': l.tax_rate, 'vat': l.tax_amount, 'total': l.line_total}
                  for l in invoice.lines.select_related('uom')],
        'totals': {'value': invoice.gross_amount, 'discount': invoice.discount_amount,
                   'taxable_value': invoice.net_amount, 'vat': invoice.tax_amount, 'total': invoice.grand_total},
    }


def unposted_direct_value(customer, exclude=None):
    """Direct invoices waiting for approval: on no order, so no other provider counts them yet."""
    qs = SalesInvoice.objects.filter(customer=customer, source=InvoiceSource.DIRECT,
                                     status=InvoiceStatus.PENDING_APPROVAL)
    if isinstance(exclude, SalesInvoice):
        qs = qs.exclude(pk=exclude.pk)
    return sum((i.base_total for i in qs), ZERO).quantize(CENT, ROUND_HALF_UP)


def customer_invoices(customer):
    rows = SalesInvoice.objects.filter(customer=customer).order_by('-document_date', '-created_at')[:10]
    return [{'id': str(i.pk), 'invoice_no': i.invoice_no, 'date': i.document_date, 'due_date': i.due_date,
             'total': i.grand_total, 'open': i.open_amount, 'status': i.status, 'payment_status': i.payment_status}
            for i in rows]
