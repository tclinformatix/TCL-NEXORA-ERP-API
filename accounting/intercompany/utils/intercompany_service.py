"""
The mirrored inter-company flow. The seller's documents drive the buyer's:

    seller order approved / amended / closed / cancelled → buyer PO created APPROVED / kept in step
    seller delivery dispatched                           → buyer GRN, DRAFT (the buyer approves it)
    seller delivery reversed                             → draft GRN deleted; anything further → EXCEPTION
    seller invoice posted  ┐ both, whichever is last     → buyer vendor bill, DRAFT (the buyer submits it;
    buyer GRN approved     ┘                               the usual three-way match runs then)
    seller invoice reversed                              → draft bill deleted; anything further → EXCEPTION

and one flow the other way, driven by the buyer:

    buyer debit note posted (return)                     → seller sales return, DRAFT (DAMAGED, against the
                                                           posted invoice that billed the goods, if any); the
                                                           seller receives it, which raises the credit note
    buyer debit note posted (price adjustment)           → seller credit note, DRAFT, on the billed invoice lines
    seller return / credit note cancelled or reversed    → EXCEPTION (the buyer's note stays posted)

A buyer debit note is the buyer's own decision, so a seller-side problem never blocks it: the
link is flagged EXCEPTION with the reason and the seller raises the document by hand.

Everything runs inside the seller document's own transaction, so a seller step never commits
without its mirror. The buyer documents belong to the relation's ``buyer_agent``, which is how
they get the buyer company's numbering.

Posting: an inter-company customer's receivable is the relation's due-from account
(``SalesAccounts.receivable``); the bill on a mirrored PO credits the due-to account
(``payable_account``).
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounting.intercompany.models import (
    IntercompanyDeliveryLink, IntercompanyInvoiceLink, IntercompanyLineLink, IntercompanyOrderLink,
    IntercompanyRelation, IntercompanyReturnLink, LinkStatus,
)
from accounting.intercompany.utils.item_mapping import map_lines

ZERO = Decimal('0')
INTERCOMPANY = 'INTERCOMPANY'


# ── relation ────────────────────────────────────────────────────────────────────────────────────

def base_currency(company):
    from accounting.models import CompanyAccountingConfig
    config = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
    return getattr(config, 'currency', None)


def validate_relation(data):
    """
    ``data``: the relation's fields (instances). Raises a field-keyed ValidationError.
    Used by the serializer on save and again before every mirror, so a relation broken after
    it was saved (an account moved, the agent left) is caught before anything is written.
    """
    from inventory_management.reports.base.domain import scope_to_company
    from inventory_management.warehouse_management.models import Warehouse
    seller, buyer = data.get('company'), data.get('buyer_company')
    errors = {}
    if seller is None or buyer is None:
        raise ValidationError({'buyer_company': 'Choose the selling and the buying company.'})
    if seller.pk == buyer.pk:
        raise ValidationError({'buyer_company': 'A company cannot trade with itself.'})

    from system_manager.utils.company_config import account_types_for

    def account(field, owner, group, what, required=True):
        types = account_types_for([group])
        acc = data.get(field)
        if acc is None:
            if required:
                errors[field] = f'Choose the {what}.'
            return
        if acc.company_id != owner.pk:
            errors[field] = f'{acc.code} belongs to another company.'
        elif acc.account_type not in types:
            errors[field] = f'{acc.code} is a {acc.account_type.lower()} account; the {what} must be {group}.'

    customer = data.get('seller_customer')
    if customer is None:
        errors['seller_customer'] = 'Choose the customer that stands for the buyer.'
    elif customer.company_id != seller.pk:
        errors['seller_customer'] = f'{customer.customer_name} is not a {seller.company_name} customer.'
    elif customer.customer_type != INTERCOMPANY or customer.intercompany_company_id != buyer.pk:
        errors['seller_customer'] = (f'{customer.customer_name} must be an inter-company customer whose sister '
                                     f'company is {buyer.company_name}.')
    account('due_from_account', seller, 'asset', 'due-from account')
    account('ic_revenue_account', seller, 'income', 'inter-company revenue account', required=False)
    price_list = data.get('price_list')
    if price_list is not None and (price_list.company_id != seller.pk or price_list.kind != INTERCOMPANY):
        errors['price_list'] = f'Choose a {seller.company_name} inter-company price list.'

    vendor = data.get('buyer_vendor')
    if vendor is None:
        errors['buyer_vendor'] = 'Choose the vendor that stands for the seller.'
    elif vendor.company_id != buyer.pk:
        errors['buyer_vendor'] = f'{vendor.supplier_name} is not a {buyer.company_name} vendor.'
    account('due_to_account', buyer, 'liability', 'due-to account')
    warehouse = data.get('receiving_warehouse')
    if warehouse is None:
        errors['receiving_warehouse'] = 'Choose where the buyer receives the goods.'
    elif not scope_to_company(Warehouse.objects.filter(pk=warehouse.pk), buyer).exists():
        errors['receiving_warehouse'] = f'{warehouse.name} is not a {buyer.company_name} warehouse.'
    elif not warehouse.cost_center_id:
        errors['receiving_warehouse'] = f'{warehouse.name} has no cost center; receipts need one.'
    agent = data.get('buyer_agent')
    if agent is None:
        errors['buyer_agent'] = 'Choose the buyer employee who owns the mirrored documents.'
    elif str(agent.company_reference_id) != str(buyer.reference_id):
        errors['buyer_agent'] = f'{agent.employee_full_name} is not a {buyer.company_name} employee.'

    seller_ccy, buyer_ccy = base_currency(seller), base_currency(buyer)
    if seller_ccy is None or buyer_ccy is None:
        errors['buyer_company'] = 'Both companies need a base currency in their accounting configuration.'
    elif seller_ccy.code != buyer_ccy.code:
        errors['buyer_company'] = (f'{seller.company_name} keeps its books in {seller_ccy.code} and '
                                   f'{buyer.company_name} in {buyer_ccy.code}; inter-company trade needs one currency.')
    if errors:
        raise ValidationError(errors)


def _fields(relation):
    return {f: getattr(relation, f) for f in (
        'company', 'buyer_company', 'seller_customer', 'due_from_account', 'ic_revenue_account', 'price_list',
        'buyer_vendor', 'due_to_account', 'receiving_warehouse', 'buyer_agent')}


def relation_for_customer(company, customer):
    """The active relation in which ``customer`` is the buyer, or None."""
    if customer is None or getattr(customer, 'customer_type', None) != INTERCOMPANY:
        return None
    return (IntercompanyRelation.objects.filter(company=company, seller_customer=customer, is_active=True)
            .select_related('company', 'buyer_company', 'due_from_account', 'ic_revenue_account',
                            'due_to_account', 'buyer_vendor', 'buyer_agent', 'receiving_warehouse').first())


def _require_relation(company, customer):
    relation = relation_for_customer(company, customer)
    if relation is None:
        raise ValidationError(
            f'{customer.customer_name} has no active inter-company relation. Set one up under '
            'Sales → Inter-company before trading with it.')
    try:
        validate_relation(_fields(relation))
    except ValidationError as exc:
        raise ValidationError(f'The inter-company relation {relation} needs fixing first: '
                              + '; '.join(f'{k}: {" ".join(v)}' for k, v in exc.message_dict.items()))
    return relation


# ── order → purchase order ──────────────────────────────────────────────────────────────────────

def validate_order(order):
    """At submit: an inter-company order needs a usable relation and a buyer item for every line."""
    relation = _require_relation(order.company, order.customer)
    currency = getattr(order, 'currency', None)
    base = base_currency(relation.buyer_company)
    if currency is not None and base is not None and currency.code != base.code:
        raise ValidationError({'currency': f'Inter-company orders are in {base.code}.'})
    map_lines(relation, list(order.lines.select_related('item', 'uom')))
    return relation


def _buyer_vat_code(company, rate):
    from accounting.tax_management.models import TaxCode, TaxType
    if not rate:
        return None
    return TaxCode.objects.filter(company=company, tax_type=TaxType.VAT_INPUT, rate=rate).order_by('code').first()


def _po_line_values(line):
    has_vat = bool(line.tax_amount)
    return {'ordered_quantity': line.quantity, 'unit_price': line.unit_price,
            'discount_amount': line.line_discount + line.header_discount,
            'value_added_tax_percentage': line.tax_rate if has_vat else ZERO}


def _create_po(order, relation, mapped):
    from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderStatusChoices
    agent, buyer, currency = relation.buyer_agent, relation.buyer_company, base_currency(relation.buyer_company)
    warehouse = relation.receiving_warehouse
    po = PurchaseOrder(
        company=buyer, supplier=relation.buyer_vendor, purchaser=agent, purchase_currency=currency,
        exchange_currency=currency, exchange_rate=Decimal('1'), status=PurchaseOrderStatusChoices.APPROVED,
        expected_delivery_date=order.requested_date or order.document_date,
        delivery_address=warehouse.address or warehouse.name, po_creation_mode='direct',
        remarks=f'Inter-company order {order.order_no} from {order.company.company_name}.',
        created_by=agent, last_updated_by=agent, approved_by=agent, approved_at=timezone.now())
    po.save()
    link = IntercompanyOrderLink.objects.create(relation=relation, sales_order=order, purchase_order=po)
    for line, item, uom in mapped:
        _add_po_line(link, line, item, uom)
    return link


def _add_po_line(link, line, item, uom):
    from procurement.purchase_order.models import PurchaseOrderLineItems
    po, agent = link.purchase_order, link.relation.buyer_agent
    last = po.line_items.order_by('-line_no').values_list('line_no', flat=True).first() or 0
    values = _po_line_values(line)
    po_line = PurchaseOrderLineItems.objects.create(
        purchase_order=po, line_no=last + 1, item=item, order_unit=uom,
        description=line.description or line.item.name,
        vat_tax_code=_buyer_vat_code(po.company, values['value_added_tax_percentage']),
        created_by=agent, last_updated_by=agent, **values)
    IntercompanyLineLink.objects.create(order_link=link, sales_order_line=line, po_line=po_line)


def _sync_po(link, mapped):
    """Bring the PO's lines in step with an amended order. Received quantity is never undercut."""
    from procurement.purchase_order.models import PurchaseOrderLineItems
    keep = set()
    for line, item, uom in mapped:
        existing = IntercompanyLineLink.objects.filter(sales_order_line=line).select_related('po_line').first()
        if existing is None:
            _add_po_line(link, line, item, uom)
            keep.add(IntercompanyLineLink.objects.get(sales_order_line=line).po_line_id)
            continue
        po_line, values = existing.po_line, _po_line_values(line)
        if values['ordered_quantity'] < po_line.received_quantity:
            raise ValidationError(f'{line.item.name}: the buyer has already received {po_line.received_quantity:,.3f}.')
        PurchaseOrderLineItems.objects.filter(pk=po_line.pk).update(
            vat_tax_code=_buyer_vat_code(link.purchase_order.company, values['value_added_tax_percentage']),
            **values)
        keep.add(po_line.pk)
    # Order lines removed by the amendment: their PO lines go too, unless already received.
    for po_line in link.purchase_order.line_items.exclude(pk__in=keep):
        if po_line.received_quantity:
            raise ValidationError(f'{po_line.item.name} has been received by the buyer and cannot be removed.')
        po_line.delete()


def on_order_approved(order):
    """Called inside ``approve_sales_order`` (and an amendment applied without re-approval)."""
    if order.order_type != INTERCOMPANY:
        return None
    from procurement.purchase_order.utils.purchase_order_utils import recalculate_po_totals
    relation = validate_order(order)
    mapped = map_lines(relation, list(order.lines.select_related('item', 'uom')))
    link = IntercompanyOrderLink.objects.filter(sales_order=order).select_related('purchase_order').first()
    if link is None:
        link = _create_po(order, relation, mapped)
    else:
        _sync_po(link, mapped)
    recalculate_po_totals(link.purchase_order)
    return link


def on_order_ended(order, cancelled):
    """Close: the PO keeps what was delivered. Cancel: nothing was delivered, so the PO is cancelled."""
    from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices
    from procurement.purchase_order.utils.purchase_order_utils import recalculate_po_totals
    link = IntercompanyOrderLink.objects.filter(sales_order=order).select_related('purchase_order').first()
    if link is None:
        return
    po = link.purchase_order
    if cancelled:
        PurchaseOrder.objects.filter(pk=po.pk).update(status=PurchaseOrderStatusChoices.CANCELLED,
                                                      remarks=f'{po.remarks or ""} Seller order cancelled.'.strip())
        return
    for line_link in link.lines.select_related('sales_order_line', 'po_line'):
        quantity = max(line_link.sales_order_line.delivered_quantity, line_link.po_line.received_quantity)
        PurchaseOrderLineItems.objects.filter(pk=line_link.po_line_id).update(ordered_quantity=quantity)
    recalculate_po_totals(po)


# ── delivery → GRN ──────────────────────────────────────────────────────────────────────────────

def on_delivery_dispatched(delivery):
    from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService
    link = IntercompanyOrderLink.objects.filter(sales_order_id=delivery.sales_order_id).select_related(
        'relation__buyer_agent', 'purchase_order').first()
    if link is None:
        return None
    relation = link.relation
    rows = []
    for d_line in delivery.lines.select_related('sales_order_line'):
        line_link = IntercompanyLineLink.objects.filter(sales_order_line_id=d_line.sales_order_line_id).first()
        if line_link is None:
            raise ValidationError(f'{d_line.item.name} is not on the buyer purchase order {link.purchase_order.po_no}.')
        rows.append({'po_line': line_link.po_line, 'received_quantity': d_line.quantity})
    grn, _ = GRNCreationService(relation.buyer_agent).create_po_grn(
        po=link.purchase_order, warehouse_id=relation.receiving_warehouse_id, challan_no=delivery.delivery_no,
        receive_date=timezone.localdate(), lines=rows, strict=True,
        remarks=f'Inter-company delivery {delivery.delivery_no} from {delivery.company.company_name}.')
    return IntercompanyDeliveryLink.objects.create(order_link=link, delivery=delivery, grn=grn, grn_no=grn.grn_no)


def on_delivery_reversed(delivery):
    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteStatus
    link = IntercompanyDeliveryLink.objects.filter(delivery=delivery).select_related('grn').first()
    if link is None:
        return None
    grn = link.grn
    if grn is None or grn.status == GoodsReceiptNoteStatus.DRAFT:
        if grn is not None:
            grn.delete()
            link.grn = None
        link.status, link.message = LinkStatus.CANCELLED, 'Seller delivery reversed; the draft buyer GRN was deleted.'
    else:
        link.status = LinkStatus.EXCEPTION
        link.message = (f'Seller delivery reversed, but buyer GRN {grn.grn_no} is already '
                        f'{grn.get_status_display().lower()}. The buyer must reverse or reject it.')
    link.save(update_fields=['grn', 'status', 'message', 'last_updated_at'])
    return link


# ── invoice → vendor bill ───────────────────────────────────────────────────────────────────────

def _order_link_for_invoice(invoice):
    """The one order link every line of an inter-company invoice comes through (via its delivery)."""
    links = set()
    for line in invoice.lines.select_related('delivery_line__delivery'):
        d_link = (IntercompanyDeliveryLink.objects.filter(delivery_id=line.delivery_line.delivery_id).first()
                  if line.delivery_line_id else None)
        if d_link is None:
            raise ValidationError('Inter-company invoices are raised from deliveries, so every line can be '
                                  'matched to the buyer receipt. Invoice the delivery instead.')
        links.add(d_link.order_link_id)
    if len(links) != 1:
        raise ValidationError('An inter-company invoice must cover deliveries of one order only.')
    return IntercompanyOrderLink.objects.select_related('relation__buyer_agent', 'purchase_order').get(pk=links.pop())


def validate_invoice(invoice):
    """At submit: only an inter-company customer's invoice is checked."""
    if relation_for_customer(invoice.company, invoice.customer) is None:
        return None
    if not invoice.lines.exists():
        return None
    return _order_link_for_invoice(invoice)


def on_invoice_posted(invoice):
    if relation_for_customer(invoice.company, invoice.customer) is None:
        return None
    link = IntercompanyInvoiceLink.objects.create(order_link=_order_link_for_invoice(invoice), invoice=invoice)
    try_mirror_bill(link)
    return link


def _bill_rows(link):
    """Bill lines for the invoice, or None while any buyer GRN it needs is not yet approved."""
    from inventory_management.manage_material_recieve.models import GoodsReceiptNoteStatus
    rows = []
    for line in link.invoice.lines.select_related('delivery_line'):
        d_link = IntercompanyDeliveryLink.objects.select_related('grn').get(delivery_id=line.delivery_line.delivery_id)
        grn = d_link.grn
        if grn is None or grn.status != GoodsReceiptNoteStatus.APPROVED or grn.is_reversed:
            return None
        po_line_id = IntercompanyLineLink.objects.get(sales_order_line_id=line.delivery_line.sales_order_line_id).po_line_id
        grn_line = grn.line_items.get(po_line_item_id=po_line_id)
        rows.append({'grn_line': str(grn_line.pk), 'billed_quantity': line.quantity,
                     'invoice_unit_price': line.unit_price,
                     'discount_amount': line.line_discount + line.header_discount,
                     'vat_percentage': line.tax_rate if line.tax_amount else ZERO})
    return rows


def try_mirror_bill(link):
    """Create the buyer bill once the invoice is posted and every GRN it covers is approved. Idempotent."""
    from procurement.vendor_bill.models import VendorBill
    from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
    from sales.sales_invoice.models import InvoiceStatus
    link = IntercompanyInvoiceLink.objects.select_for_update().select_related(
        'invoice', 'order_link__relation__buyer_agent', 'order_link__purchase_order').get(pk=link.pk)
    if link.status != LinkStatus.AWAITING_GRN or link.invoice.status != InvoiceStatus.POSTED:
        return None
    rows = _bill_rows(link)
    if rows is None:
        return None
    invoice, relation = link.invoice, link.order_link.relation
    bill = VendorBillService().create_bill({
        'purchase_order': str(link.order_link.purchase_order_id),
        'supplier_invoice_no': invoice.invoice_no, 'supplier_invoice_date': invoice.document_date,
        'supplier_invoice_received_date': timezone.localdate(), 'line_items': rows,
        'remarks': f'Inter-company invoice {invoice.invoice_no} from {invoice.company.company_name}.',
    }, relation.buyer_agent)
    VendorBill.objects.filter(pk=bill.pk).update(is_system_created=True)
    link.vendor_bill, link.bill_no, link.status, link.message = bill, bill.bill_no, LinkStatus.BILLED, ''
    link.save(update_fields=['vendor_bill', 'bill_no', 'status', 'message', 'last_updated_at'])
    return bill


def on_grn_approved(grn):
    """Called at the end of the GRN approval cascade: bill any invoice that was waiting for this receipt."""
    d_link = IntercompanyDeliveryLink.objects.filter(grn=grn).first()
    if d_link is None:
        return []
    waiting = IntercompanyInvoiceLink.objects.filter(order_link_id=d_link.order_link_id, status=LinkStatus.AWAITING_GRN)
    return [bill for bill in (try_mirror_bill(link) for link in waiting) if bill is not None]


def on_invoice_reversed(invoice):
    from procurement.vendor_bill.models import BillStatus
    link = IntercompanyInvoiceLink.objects.filter(invoice=invoice).select_related('vendor_bill').first()
    if link is None:
        return None
    bill = link.vendor_bill
    if bill is None or bill.status == BillStatus.DRAFT:
        if bill is not None:
            bill.delete()
            link.vendor_bill = None
        link.status = LinkStatus.CANCELLED
        link.message = 'Seller invoice reversed' + ('; the draft buyer bill was deleted.' if bill else '.')
    else:
        link.status = LinkStatus.EXCEPTION
        link.message = (f'Seller invoice reversed, but buyer bill {bill.bill_no} is already '
                        f'{bill.get_status_display().lower()}. The buyer must reverse or reject it.')
    link.save(update_fields=['vendor_bill', 'status', 'message', 'last_updated_at'])
    return link


# ── buyer debit note → seller sales return / credit note ────────────────────────────────────────

def _message(error):
    if hasattr(error, 'message_dict'):
        return ' '.join(m for msgs in error.message_dict.values() for m in msgs)
    return ' '.join(error.messages)


def _seller_line(order_link, delivery, grn_line):
    """The seller delivery line a buyer GRN line received."""
    line_link = IntercompanyLineLink.objects.filter(order_link=order_link, po_line_id=grn_line.po_line_item_id).first()
    d_line = line_link and delivery.lines.filter(sales_order_line_id=line_link.sales_order_line_id).first()
    if d_line is None:
        raise ValidationError(f'GRN line {grn_line.line_no} has no matching line on delivery {delivery.delivery_no}.')
    return d_line


def _billing_invoices(order_link, delivery):
    """The seller's posted inter-company invoices that bill ``delivery``, oldest first."""
    from sales.sales_invoice.models import InvoiceStatus
    return [link.invoice for link in IntercompanyInvoiceLink.objects.filter(
        order_link=order_link, invoice__status=InvoiceStatus.POSTED,
        invoice__lines__delivery_line__delivery=delivery,
    ).select_related('invoice').distinct().order_by('invoice__document_date', 'created_at')]


def _return_plan(dn, order_link, delivery):
    """(invoice or None, [{delivery_line, quantity, condition}]): what the seller takes back, against the
    invoice that billed it (billed goods first, then unbilled). One seller return per debit note."""
    from sales.sales_return.models import ReturnCondition
    from sales.sales_return.utils.return_service import returnable_lines
    invoices = _billing_invoices(order_link, delivery)
    # Per invoice only the lines it bills (returnable_lines falls back to the unbilled room for the rest).
    room = {inv: {r['id']: r['returnable'] for r in returnable_lines(delivery, inv)
                  if inv is None or r['invoice_line']} for inv in invoices + [None]}
    plan = {}
    for dn_line in dn.line_items.select_related('grn_line', 'item'):
        d_line = _seller_line(order_link, delivery, dn_line.grn_line)
        left = dn_line.quantity or ZERO
        for invoice in invoices + [None]:
            take = min(left, room[invoice].get(str(d_line.pk), ZERO))
            if take <= ZERO:
                continue
            room[invoice][str(d_line.pk)] -= take
            rows = plan.setdefault(invoice, {})
            rows[d_line.pk] = rows.get(d_line.pk, ZERO) + take
            left -= take
        if left > ZERO:
            raise ValidationError(f'{d_line.item.name}: {dn_line.quantity:,.3f} {d_line.uom.symbol} came back, but '
                                  f'only {dn_line.quantity - left:,.3f} of delivery {delivery.delivery_no} can still '
                                  'be taken back.')
    if len(plan) > 1:
        raise ValidationError(f'The returned goods were billed on different invoices '
                              f'({", ".join(i.invoice_no if i else "not invoiced" for i in plan)}); '
                              'raise one sales return per invoice by hand.')
    invoice, rows = plan.popitem()
    return invoice, [{'delivery_line': pk, 'quantity': qty, 'condition': ReturnCondition.DAMAGED}
                     for pk, qty in rows.items()]


def _mirror_return(dn, link, d_link):
    from sales.sales_return.utils import return_service
    delivery = d_link.delivery
    invoice, selections = _return_plan(dn, link.order_link, delivery)
    owner = delivery.created_by or link.order_link.relation.created_by
    sales_return = return_service.create_return(delivery, owner, selections, {
        'invoice': invoice, 'return_date': timezone.localdate(),
        'reason': f'Inter-company return {dn.debit_note_no}'[:255],
        'notes': f'Rejected by {dn.company.company_name} on GRN {dn.grn.grn_no}; '
                 f'their debit note {dn.debit_note_no} is posted. Receive the goods to raise the credit note.'
                 if invoice else
                 f'Rejected by {dn.company.company_name} on GRN {dn.grn.grn_no} before it was invoiced; '
                 f'their debit note {dn.debit_note_no} is posted.'})
    link.sales_return, link.return_no = sales_return, sales_return.return_no


def _mirror_price_adjustment(dn, link, d_link):
    """The billed part of the buyer's price claim, as credits on the invoice lines that billed those goods."""
    from sales.sales_invoice.models import SalesInvoiceLine
    from sales.sales_return.utils.note_service import credit_note_for_price_adjustment
    delivery = d_link.delivery
    per_invoice, unbilled = {}, ZERO
    for dn_line in dn.line_items.select_related('grn_line'):
        credits = dn_line.bill_credits or []
        unbilled += dn_line.clearing_amount_base or ZERO
        d_line = _seller_line(link.order_link, delivery, dn_line.grn_line) if credits else None
        for credit in credits:
            bill_link = IntercompanyInvoiceLink.objects.filter(vendor_bill_id=credit['vendor_bill']) \
                .select_related('invoice').first()
            if bill_link is None:
                raise ValidationError(f'Bill {credit.get("bill_no")} is not an inter-company bill.')
            invoice = bill_link.invoice
            invoice_line = SalesInvoiceLine.objects.filter(invoice=invoice, delivery_line=d_line).first()
            if invoice_line is None:
                raise ValidationError(f'Invoice {invoice.invoice_no} does not bill {d_line.item.name} '
                                      f'from {delivery.delivery_no}.')
            rate = invoice.exchange_rate or Decimal('1')
            amounts = per_invoice.setdefault(invoice, {})
            amounts[invoice_line] = amounts.get(invoice_line, ZERO) + Decimal(credit['goods_base']) / rate
    if not per_invoice:
        raise ValidationError('The price adjustment is on goods the seller has not invoiced yet: '
                              'the seller should invoice them at the adjusted price.')
    if len(per_invoice) > 1:
        raise ValidationError(f'The adjusted goods were billed on different invoices '
                              f'({", ".join(i.invoice_no for i in per_invoice)}); raise one credit note per invoice.')
    invoice, amounts = per_invoice.popitem()
    owner = delivery.created_by or link.order_link.relation.created_by
    note = credit_note_for_price_adjustment(
        invoice, owner, [{'invoice_line': line, 'amount': amount} for line, amount in amounts.items()], {
            'customer_reference': dn.debit_note_no,
            'notes': f'Price adjustment claimed by {dn.company.company_name} on GRN {dn.grn.grn_no} '
                     f'(their debit note {dn.debit_note_no}).'})
    link.credit_note, link.note_no = note, note.note_no
    if unbilled > ZERO:
        link.message = (f'{unbilled:,.2f} of the adjustment is on goods not invoiced yet: invoice them at the '
                        'adjusted price.')


def on_debit_note_posted(dn):
    """Mirror a posted buyer debit note into the seller. Never raises for a seller-side problem."""
    from procurement.purchase_debit_note.models import DebitNoteReasonType
    if dn.reason_type == DebitNoteReasonType.SCRAP or dn.purchase_order_id is None:
        return None
    order_link = IntercompanyOrderLink.objects.filter(purchase_order_id=dn.purchase_order_id).select_related(
        'relation__created_by').first()
    if order_link is None or dn.supplier_id != order_link.relation.buyer_vendor_id:
        return None
    if IntercompanyReturnLink.objects.filter(debit_note=dn).exists():
        return None
    link = IntercompanyReturnLink(order_link=order_link, debit_note=dn)
    d_link = IntercompanyDeliveryLink.objects.filter(order_link=order_link, grn_id=dn.grn_id).select_related(
        'delivery__created_by').first()
    try:
        if d_link is None:
            raise ValidationError(f'GRN {dn.grn.grn_no} was not mirrored from a seller delivery.')
        with transaction.atomic():
            if dn.reason_type == DebitNoteReasonType.RETURN:
                _mirror_return(dn, link, d_link)
            else:
                _mirror_price_adjustment(dn, link, d_link)
    except ValidationError as error:
        link.sales_return = link.credit_note = None
        link.return_no = link.note_no = ''
        link.status = LinkStatus.EXCEPTION
        link.message = (f'Not mirrored to {order_link.relation.company.company_name}: {_message(error)}')
    link.save()
    return link


def on_return_received(sales_return):
    """The seller took the goods back: link the credit note it raised; unbilled goods need none."""
    link = IntercompanyReturnLink.objects.filter(sales_return=sales_return).first()
    if link is None:
        return None
    note = getattr(sales_return, 'credit_note', None)
    if note is not None:
        link.credit_note, link.note_no = note, note.note_no
    else:
        link.status, link.message = LinkStatus.CREDITED, 'Goods taken back before they were invoiced; nothing to credit.'
    link.save(update_fields=['credit_note', 'note_no', 'status', 'message', 'last_updated_at'])
    return link


def on_credit_note_posted(note):
    return IntercompanyReturnLink.objects.filter(credit_note=note).exclude(status=LinkStatus.EXCEPTION).update(
        status=LinkStatus.CREDITED, last_updated_at=timezone.now())


def _flag_ended(links, what):
    for link in links.select_related('debit_note'):
        link.status = LinkStatus.EXCEPTION
        link.message = (f'{what}, but the buyer\'s debit note {link.debit_note.debit_note_no} is still posted. '
                        'Raise it again, or the buyer reverses theirs.')
        link.save(update_fields=['status', 'message', 'last_updated_at'])


def on_return_ended(sales_return):
    _flag_ended(IntercompanyReturnLink.objects.filter(sales_return=sales_return),
                f'Seller return {sales_return.return_no} was {sales_return.get_status_display().lower()}')


def on_credit_note_ended(note):
    _flag_ended(IntercompanyReturnLink.objects.filter(credit_note=note),
                f'Seller credit note {note.note_no} was {note.get_status_display().lower()}')


# ── posting ─────────────────────────────────────────────────────────────────────────────────────

def payable_account(bill, default):
    """The account a vendor bill credits: the due-to account for the seller's bill on a mirrored PO."""
    link = IntercompanyOrderLink.objects.filter(purchase_order_id=bill.purchase_order_id).select_related(
        'relation__due_to_account').first()
    if link is not None and bill.supplier_id == link.relation.buyer_vendor_id:
        return link.relation.due_to_account
    return default


# ── document summaries (detail pages) ───────────────────────────────────────────────────────────

def _relation_brief(relation):
    return {'relation': str(relation.pk), 'seller': relation.company.company_name,
            'buyer': relation.buyer_company.company_name}


def summary_for(document):
    """What a detail page shows about the other side, or None. Works for SO, delivery, invoice, PO, and
    the return leg: sales return, credit note and the buyer's debit note."""
    from procurement.purchase_debit_note.models import ProcurementDebitNote
    from procurement.purchase_order.models import PurchaseOrder
    from sales.sales_return.models import CreditNote, SalesReturn
    from sales.delivery.models import Delivery
    from sales.sales_invoice.models import SalesInvoice
    from sales.sales_order.models import SalesOrder
    if isinstance(document, SalesOrder):
        link = IntercompanyOrderLink.objects.filter(sales_order=document).select_related(
            'purchase_order', 'relation__company', 'relation__buyer_company').first()
        return link and {**_relation_brief(link.relation), 'kind': 'purchase_order',
                         'id': str(link.purchase_order_id), 'number': link.purchase_order.po_no,
                         'status': link.purchase_order.status}
    if isinstance(document, PurchaseOrder):
        link = IntercompanyOrderLink.objects.filter(purchase_order=document).select_related(
            'sales_order', 'relation__company', 'relation__buyer_company').first()
        return link and {**_relation_brief(link.relation), 'kind': 'sales_order',
                         'id': str(link.sales_order_id), 'number': link.sales_order.order_no,
                         'status': link.sales_order.status}
    if isinstance(document, Delivery):
        link = IntercompanyDeliveryLink.objects.filter(delivery=document).select_related(
            'grn', 'order_link__relation__company', 'order_link__relation__buyer_company').first()
        return link and {**_relation_brief(link.order_link.relation), 'kind': 'grn',
                         'id': str(link.grn_id) if link.grn_id else None, 'number': link.grn_no,
                         'status': link.grn.status if link.grn_id else None,
                         'link_status': link.status, 'message': link.message}
    if isinstance(document, (SalesReturn, CreditNote)):
        field = 'sales_return' if isinstance(document, SalesReturn) else 'credit_note'
        link = IntercompanyReturnLink.objects.filter(**{field: document}).select_related(
            'debit_note', 'order_link__relation__company', 'order_link__relation__buyer_company').first()
        return link and {**_relation_brief(link.order_link.relation), 'kind': 'debit_note',
                         'id': str(link.debit_note_id), 'number': link.debit_note.debit_note_no,
                         'status': link.debit_note.status, 'link_status': link.status, 'message': link.message}
    if isinstance(document, ProcurementDebitNote):
        link = IntercompanyReturnLink.objects.filter(debit_note=document).select_related(
            'sales_return', 'credit_note', 'order_link__relation__company',
            'order_link__relation__buyer_company').first()
        if link is None:
            return None
        if link.credit_note_id or not link.sales_return_id:
            kind, doc, number = 'credit_note', link.credit_note, link.note_no
        else:
            kind, doc, number = 'sales_return', link.sales_return, link.return_no
        return {**_relation_brief(link.order_link.relation), 'kind': kind, 'id': str(doc.pk) if doc else None,
                'number': number, 'status': doc.status if doc else None, 'link_status': link.status,
                'message': link.message}
    if isinstance(document, SalesInvoice):
        link = IntercompanyInvoiceLink.objects.filter(invoice=document).select_related(
            'vendor_bill', 'order_link__relation__company', 'order_link__relation__buyer_company').first()
        return link and {**_relation_brief(link.order_link.relation), 'kind': 'vendor_bill',
                         'id': str(link.vendor_bill_id) if link.vendor_bill_id else None, 'number': link.bill_no,
                         'status': link.vendor_bill.status if link.vendor_bill_id else None,
                         'link_status': link.status, 'message': link.message}
    return None
