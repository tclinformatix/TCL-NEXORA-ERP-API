"""
The mirrored inter-company flow. The seller's documents drive the buyer's:

    seller order approved / amended / closed / cancelled → buyer PO created APPROVED / kept in step
    seller delivery dispatched                           → buyer GRN, DRAFT (the buyer approves it)
    seller delivery reversed                             → draft GRN deleted; anything further → EXCEPTION
    seller invoice posted  ┐ both, whichever is last     → buyer vendor bill, DRAFT (the buyer submits it;
    buyer GRN approved     ┘                               the usual three-way match runs then)
    seller invoice reversed                              → draft bill deleted; anything further → EXCEPTION

Everything runs inside the seller document's own transaction, so a seller step never commits
without its mirror. The buyer documents belong to the relation's ``buyer_agent``, which is how
they get the buyer company's numbering.

Posting: an inter-company customer's receivable is the relation's due-from account
(``SalesAccounts.receivable``); the bill on a mirrored PO credits the due-to account
(``payable_account``).
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from accounting.intercompany.models import (
    IntercompanyDeliveryLink, IntercompanyInvoiceLink, IntercompanyLineLink, IntercompanyOrderLink,
    IntercompanyRelation, LinkStatus,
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
    """What a detail page shows about the other side, or None. Works for SO, delivery, invoice and PO."""
    from procurement.purchase_order.models import PurchaseOrder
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
    if isinstance(document, SalesInvoice):
        link = IntercompanyInvoiceLink.objects.filter(invoice=document).select_related(
            'vendor_bill', 'order_link__relation__company', 'order_link__relation__buyer_company').first()
        return link and {**_relation_brief(link.order_link.relation), 'kind': 'vendor_bill',
                         'id': str(link.vendor_bill_id) if link.vendor_bill_id else None, 'number': link.bill_no,
                         'status': link.vendor_bill.status if link.vendor_bill_id else None,
                         'link_status': link.status, 'message': link.message}
    return None
