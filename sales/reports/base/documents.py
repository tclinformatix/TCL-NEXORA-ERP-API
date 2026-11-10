"""
Billing documents as report rows: posted sales invoices and debit notes add, posted credit notes
subtract. Base currency (document amount × its exchange rate), so customers billed in different
currencies add up.

Posted documents only. A reversed invoice drops out of every period here, whereas the revenue
ledger (``sales.revenue.utils.revenue_ledger``) shows it in its month and the reversal in the
reversal's month — over any window containing both they agree, and the register says so.

    billing_documents(company, date_from, date_to, **filters) -> [doc row]
    billing_lines(company, date_from, date_to, **filters)     -> [line row]
    customer_region(customer) -> str
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q

ZERO = Decimal('0')
MILL = Decimal('0.001')

KIND_LABELS = {'invoice': 'Invoice', 'debit_note': 'Debit note', 'credit_note': 'Credit note'}
# Same-day documents: what was billed before what adjusts it.
KIND_ORDER = {kind: i for i, kind in enumerate(KIND_LABELS)}
UNSPECIFIED = 'Unspecified'


def _m(value):
    return Decimal(str(value or 0)).quantize(MILL, ROUND_HALF_UP)


def _employee_name(employee):
    return getattr(employee, 'employee_full_name', '') or ''


def customer_region(customer, cache=None):
    """
    The customer's region: district of its default billing address, else its city. There is no
    region field on the customer; the billing address is what a sales team divides territories by.
    """
    if cache is not None and customer.pk in cache:
        return cache[customer.pk]
    from customer_management.models import AddressType
    address = (customer.addresses.filter(address_type=AddressType.BILLING).order_by('-is_default').first()
               or customer.addresses.order_by('-is_default').first())
    region = ((address.district or address.city) if address else '') or UNSPECIFIED
    if cache is not None:
        cache[customer.pk] = region
    return region


def _sources():
    """kind, header model, line model, line → header field, number field, posted status, sign."""
    from sales.sales_invoice.models import InvoiceStatus, SalesInvoice, SalesInvoiceLine
    from sales.sales_return.models import CreditNote, CreditNoteLine, DebitNote, DebitNoteLine, NoteStatus
    return (
        ('invoice', SalesInvoice, SalesInvoiceLine, 'invoice', 'invoice_no', InvoiceStatus.POSTED, 1),
        ('debit_note', DebitNote, DebitNoteLine, 'note', 'note_no', NoteStatus.POSTED, 1),
        ('credit_note', CreditNote, CreditNoteLine, 'note', 'note_no', NoteStatus.POSTED, -1),
    )


def _filtered(qs, date_from, date_to, customer=None, salesperson=None, project=None):
    qs = qs.filter(document_date__gte=date_from, document_date__lte=date_to)
    if customer is not None:
        qs = qs.filter(customer=customer)
    if project is not None:
        qs = qs.filter(project=project)
    if salesperson is not None:
        qs = qs.filter(Q(salesperson=salesperson) | Q(salesperson__isnull=True, customer__salesperson=salesperson))
    return qs


def _doc_row(kind, doc, number_field, sign, regions):
    rate = doc.exchange_rate or Decimal('1')
    salesperson = doc.salesperson or doc.customer.salesperson
    return {
        'kind': kind, 'kind_display': KIND_LABELS[kind], 'id': str(doc.pk), 'number': getattr(doc, number_field),
        'date': doc.document_date, 'customer_id': str(doc.customer_id), 'customer_name': doc.customer.customer_name,
        'customer_code': doc.customer.customer_code, 'customer_bin': doc.customer.bin_no,
        'salesperson': _employee_name(salesperson), 'region': customer_region(doc.customer, regions),
        'project': getattr(doc.project, 'project_name', '') or '',
        'currency': getattr(doc.currency, 'code', '') or '', 'rate': rate,
        'net': _m(sign * doc.net_amount * rate), 'tax': _m(sign * doc.tax_amount * rate),
        'total': _m(sign * doc.grand_total * rate), 'sign': sign, 'obj': doc,
    }


def billing_documents(company, date_from, date_to, kinds=None, **filters):
    """One row per posted invoice / debit note / credit note dated in the window, by date."""
    rows, regions = [], {}
    for kind, model, _, _, number_field, posted, sign in _sources():
        if kinds and kind not in kinds:
            continue
        qs = _filtered(model.objects.filter(company=company, status=posted), date_from, date_to, **filters)
        for doc in qs.select_related('customer__salesperson', 'salesperson', 'currency', 'project'):
            rows.append(_doc_row(kind, doc, number_field, sign, regions))
    return sorted(rows, key=lambda r: (r['date'], KIND_ORDER[r['kind']], r['number']))


def without_document(rows):
    """The rows minus the model instance ``billing_documents`` carries, for a report table."""
    return [{k: v for k, v in r.items() if k != 'obj'} for r in rows]


def billing_lines(company, date_from, date_to, kinds=None, item=None, item_category=None, **filters):
    """One row per line of those documents, with the dimensions a sales analysis groups by."""
    rows, regions = [], {}
    for kind, model, line_model, parent, number_field, posted, sign in _sources():
        if kinds and kind not in kinds:
            continue
        docs = _filtered(model.objects.filter(company=company, status=posted), date_from, date_to, **filters)
        lines = line_model.objects.filter(**{f'{parent}__in': docs})
        if item is not None:
            lines = lines.filter(item=item)
        if item_category is not None:
            lines = lines.filter(item__sub_category__category=item_category)
        for line in lines.select_related(
                f'{parent}__customer__salesperson', f'{parent}__salesperson', f'{parent}__currency',
                f'{parent}__project', 'item__sub_category__category', 'uom'):
            doc = getattr(line, parent)
            head = _doc_row(kind, doc, number_field, sign, regions)
            rate = head['rate']
            category = getattr(getattr(line.item, 'sub_category', None), 'category', None)
            rows.append({
                **{k: head[k] for k in ('kind', 'kind_display', 'id', 'number', 'date', 'customer_id',
                                        'customer_name', 'salesperson', 'region', 'project')},
                'item_id': str(line.item_id), 'item_name': line.item.name,
                'item_category': getattr(category, 'name', '') or UNSPECIFIED,
                'uom': getattr(line.uom, 'symbol', '') or '',
                'quantity': sign * line.quantity,
                'net': _m(sign * line.net_amount * rate), 'tax': _m(sign * line.tax_amount * rate),
                'total': _m(sign * line.line_total * rate),
            })
    return sorted(rows, key=lambda r: (r['date'], KIND_ORDER[r['kind']], r['number']))
