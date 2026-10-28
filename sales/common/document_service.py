"""
Writes the priced lines of a sales document and its totals — the one path every quotation, order,
invoice and credit note line goes through, so pricing, VAT and the discount gate cannot drift
between documents.

    apply_lines(document, rows, can_override_discount=False, extra_fields=(), can_remove=None)

``rows`` are dicts with ``item`` and ``quantity`` (model instances / Decimals) and optionally
``id`` (update that line), ``uom``, ``unit_price`` (blank = resolve from the price lists),
``discount_percent``, ``discount_amount``, ``tax_code``, ``description`` and any of
``extra_fields`` (document-specific columns such as a warehouse). Existing lines not in ``rows``
are deleted; ``can_remove(line)`` may refuse that by raising.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from sales.common.document_totals import compute_document
from sales.pricing.utils.pricing_engine import check_discount, resolve_price

ZERO = Decimal('0')
SALES_TAX_TYPES_ON_LINES = ('VAT_OUTPUT',)


def _default_tax_code(document, item):
    code = getattr(item, 'default_tax_code', None)
    if code is not None and code.tax_type in SALES_TAX_TYPES_ON_LINES:
        return code
    return document.customer.default_tax_code


def price_row(document, row):
    """Fill unit price, its source and the list discount for one row (in place) and return it."""
    item = row['item']
    if item.company_id != document.company_id:
        raise ValidationError(f'{item} belongs to another company.')
    row['uom'] = row.get('uom') or item.sale_uom
    quantity = Decimal(str(row.get('quantity') or 0))
    if quantity <= ZERO:
        raise ValidationError(f'Enter a quantity for {item.name}.')
    row['quantity'] = quantity
    def resolved():
        return resolve_price(
            document.company, document.customer, item, uom=row['uom'], quantity=quantity,
            on_date=document.document_date, price_list=document.price_list, kind=document.PRICE_LIST_KIND,
            currency=document.currency)

    if row.get('unit_price') in (None, ''):
        result = resolved()
        if not result.found:
            raise ValidationError(f'No price list prices {item.name} for this customer. Enter a price.')
        row['unit_price'] = result.unit_price
        row['price_source'] = result.source
        row['price_list_id'] = result.price_list_id
        if row.get('discount_percent') in (None, '') and not row.get('discount_amount'):
            row['discount_percent'] = result.discount_percent
    else:
        row['unit_price'] = Decimal(str(row['unit_price']))
        if 'price_source' not in row:
            # A form that showed the list price sends it back; it is still the list's price.
            result = resolved()
            if result.found and result.unit_price == row['unit_price']:
                row['price_source'], row['price_list_id'] = result.source, result.price_list_id
            else:
                row['price_source'] = 'manual'
    if 'tax_code' not in row:
        row['tax_code'] = _default_tax_code(document, item)
    tax_code = row.get('tax_code')
    if tax_code is not None:
        if tax_code.company_id != document.company_id:
            raise ValidationError(f'The VAT code on {item.name} belongs to another company.')
        if tax_code.tax_type not in SALES_TAX_TYPES_ON_LINES:
            raise ValidationError(f'{tax_code.code} is not an output VAT code.')
    row['tax_rate'] = tax_code.rate if tax_code is not None else ZERO
    row['description'] = row.get('description') or item.name
    return row


def apply_lines(document, rows, can_override_discount=False, extra_fields=(), can_remove=None):
    if not rows:
        raise ValidationError('Add at least one line.')
    rows = [price_row(document, dict(row)) for row in rows]
    totals = compute_document(rows, document.header_discount_percent, document.header_discount_amount)

    for row, line_totals in zip(rows, totals.lines):
        check_discount(document.company, line_totals.gross, line_totals.line_discount, can_override_discount,
                       label=f'The discount on {row["item"].name}')
    check_discount(document.company, totals.net + totals.header_discount, totals.header_discount,
                   can_override_discount, label='The order discount')

    line_model = document.lines.model
    existing = {str(line.pk): line for line in document.lines.all()}
    kept = set()
    for number, (row, line_totals) in enumerate(zip(rows, totals.lines), start=1):
        line_id = str(row['id']) if row.get('id') else None
        if line_id and line_id not in existing:
            raise ValidationError('A line being edited does not belong to this document.')
        line = existing[line_id] if line_id else line_model(**{document.lines.field.name: document})
        values = {
            'line_no': number, 'item': row['item'], 'description': row['description'][:255], 'uom': row['uom'],
            'quantity': row['quantity'], 'unit_price': row['unit_price'], 'price_source': row['price_source'],
            'price_list_id': row.get('price_list_id'),
            'discount_percent': Decimal(str(row.get('discount_percent') or 0)),
            'discount_amount': Decimal(str(row.get('discount_amount') or 0)),
            'tax_code': row.get('tax_code'), 'tax_rate': row['tax_rate'],
            'gross_amount': line_totals.gross, 'line_discount': line_totals.line_discount,
            'header_discount': line_totals.header_discount, 'net_amount': line_totals.net,
            'tax_amount': line_totals.tax, 'line_total': line_totals.total,
        }
        values.update({field: row[field] for field in extra_fields if field in row})
        for field, value in values.items():
            setattr(line, field, value)
        line.save()
        kept.add(str(line.pk))

    for line_id, line in existing.items():
        if line_id not in kept:
            if can_remove is not None:
                can_remove(line)
            line.delete()

    document.gross_amount = totals.gross
    document.discount_amount = totals.discount
    document.net_amount = totals.net
    document.tax_amount = totals.tax
    document.grand_total = totals.total
    document.save(update_fields=['gross_amount', 'discount_amount', 'net_amount', 'tax_amount', 'grand_total',
                                 'last_updated_at'])
    return totals


def validate_header(document):
    """Same-company and same-customer checks every sales document header needs."""
    company = document.company
    customer = document.customer
    if customer.company_id != company.pk:
        raise ValidationError('The customer belongs to another company.')
    if not customer.is_active:
        raise ValidationError(f'{customer.customer_name} is inactive.')
    for field in ('currency', 'price_list', 'payment_term'):
        value = getattr(document, field)
        if value is not None and value.company_id != company.pk:
            raise ValidationError({field: 'Must belong to the same company.'})
    if document.ship_to_id and document.ship_to.customer_id != customer.pk:
        raise ValidationError({'ship_to': f'This address is not one of {customer.customer_name}\'s.'})
    if document.price_list_id and document.price_list.kind != document.PRICE_LIST_KIND:
        raise ValidationError({'price_list': f'Choose a {document.PRICE_LIST_KIND.lower()} price list.'})
    if document.payment_term_id is None:
        document.payment_term = customer.effective_payment_term
    if document.salesperson_id is None:
        document.salesperson = customer.salesperson
    if document.currency_id is None and customer.currency_id:
        document.currency = customer.currency


def write_document(document, data, employee, can_override_discount=False, extra_fields=(), can_remove=None):
    """
    Set the header fields in ``data`` on ``document`` (an unsaved instance for a create), save it
    and write its ``lines``. ``lines`` absent on an update keeps the current lines, re-priced
    against the new header (a changed discount or price list must reach the totals).
    """
    rows = data.pop('lines', None)
    for field, value in data.items():
        setattr(document, field, value)
    validate_header(document)
    is_new = document._state.adding
    if is_new:
        document.created_by = employee
    document.last_updated_by = employee
    document.save()
    if rows is None:
        if is_new:
            raise ValidationError('Add at least one line.')
        rows = [line_to_row(line, extra_fields) for line in document.lines.all()]
    apply_lines(document, rows, can_override_discount, extra_fields, can_remove)
    return document


def line_to_row(line, extra_fields=()):
    """An existing line as an ``apply_lines`` row (keeps its price, discount and VAT code)."""
    row = {'id': line.pk, 'item': line.item, 'uom': line.uom, 'quantity': line.quantity,
           'unit_price': line.unit_price, 'price_source': line.price_source, 'price_list_id': line.price_list_id,
           'discount_percent': line.discount_percent, 'discount_amount': line.discount_amount,
           'tax_code': line.tax_code, 'description': line.description}
    row.update({field: getattr(line, field) for field in extra_fields})
    return row


def document_lookups(company):
    """Pickers every sales document form needs (one call per form open)."""
    from accounting.models import Currency
    from accounting.tax_management.models import TaxCode
    from customer_management.models import PaymentTerm
    from project_management.models import Project
    from sales.pricing.models import PriceList, PriceListStatus
    from snapshot.models import EmployeeModelSnapshot
    return {
        'tax_codes': list(TaxCode.objects.filter(company=company, is_active=True, tax_type__in=SALES_TAX_TYPES_ON_LINES)
                          .values('id', 'code', 'name', 'rate')),
        'payment_terms': list(PaymentTerm.objects.filter(company=company, is_active=True)
                              .values('id', 'code', 'name', 'due_days')),
        'price_lists': list(PriceList.objects.filter(company=company, status=PriceListStatus.APPROVED)
                            .values('id', 'code', 'name', 'kind', 'version')),
        'currencies': list(Currency.objects.filter(company=company).values('id', 'code', 'name')),
        'projects': list(Project.objects.filter(project_type__company=company).values('project_code', 'project_name')),
        'salespeople': list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                            .values('employee_id', 'employee_full_name')),
    }
