"""
Context builders for the X-07 document PDFs — one function per printed document, each returning the
dict :mod:`sales.common.reports.document_pdf` lays out.

Where a JSON print endpoint already exists (proforma, challan, Mushak-6.3, statement, dunning
letter) the builder starts from that same payload, so the PDF and the JSON never disagree.

A document that is not final still prints, under a red banner naming its state ("DRAFT — not a
final document", "CANCELLED"): sales staff send draft quotations, and a cancelled order must not
print as if it stood. (The purchase order PDF refuses drafts instead; the sales side deliberately
does not.)
"""
from decimal import Decimal

from sales.common.reports.document_pdf import (
    amount_in_words, company_letterhead, day, money, qty, rate, safe_file_name, signature_boxes, text, when,
)

ZERO = Decimal('0')

LINE_COLUMNS = ['#', 'Item / Description', 'UoM', 'Qty', 'Unit Price', 'Discount', 'Net', 'VAT %', 'VAT', 'Total']
LINE_WEIGHTS = [16, 140, 30, 44, 52, 46, 54, 30, 48, 58]
LINE_ALIGNS = 'clcrrrrrrr'


def banner(status, display, final, dead=()):
    """None for a final document, else the state to print across it."""
    if status in final:
        return None
    if status in dead:
        return display.upper()
    return f'{display.upper()} — not a final document'


def currency_code(document):
    code = getattr(document.currency, 'code', None)
    if code:
        return code
    try:
        from accounting.journal.util_funcs.system_voucher_builder import base_currency
        return base_currency(document.company).code
    except Exception:
        return 'BDT'


def _billing(customer):
    from customer_management.models import AddressType
    return (customer.addresses.filter(address_type=AddressType.BILLING).order_by('-is_default').first()
            or customer.addresses.order_by('-is_default').first())


def _customer_lines(customer):
    billing = _billing(customer)
    return [
        customer.customer_name,
        f'Code: {customer.customer_code}' if customer.customer_code else '',
        billing.address_line if billing else '',
        ', '.join(p for p in (getattr(billing, 'city', ''), getattr(billing, 'district', '')) if p) if billing else '',
        f'BIN: {customer.bin_no}' if customer.bin_no else '',
        f'TIN: {customer.tin_no}' if getattr(customer, 'tin_no', '') else '',
    ]


def _address_lines(address):
    if address is None:
        return []
    return [address.label, address.address_line,
            ', '.join(p for p in (address.city, address.district) if p),
            f'Contact: {address.contact_person} {address.contact_phone}'.strip()
            if (address.contact_person or address.contact_phone) else '']


def _parties(document, ship_to=True):
    parties = [('Bill To', _customer_lines(document.customer))]
    if ship_to and document.ship_to_id:
        parties.append(('Ship To', _address_lines(document.ship_to)))
    return parties


def _line_rows(lines):
    return [[l.line_no, l.description or l.item.name, l.uom.symbol, qty(l.quantity), money(l.unit_price),
             money(l.line_discount + l.header_discount), money(l.net_amount), rate(l.tax_rate),
             money(l.tax_amount), money(l.line_total)]
            for l in lines.select_related('item', 'uom').order_by('line_no')]


def _lines_table(document, title='Lines'):
    return {'title': title, 'columns': LINE_COLUMNS, 'weights': LINE_WEIGHTS, 'aligns': LINE_ALIGNS,
            'rows': _line_rows(document.lines), 'empty': 'This document has no lines.'}


def _totals(document, code):
    rows = [('Gross', money(document.gross_amount), False)]
    if document.discount_amount:
        rows.append(('Discount', money(-document.discount_amount), False))
    rows += [('Taxable value', money(document.net_amount), False),
             ('VAT', money(document.tax_amount), False),
             (f'Total ({code})', money(document.grand_total), True)]
    return rows


def _person(employee):
    return getattr(employee, 'employee_full_name', None) or ''


def _common(document, title, number, status_banner, code, request):
    company = company_letterhead(document.company)
    return {
        'company': company, 'document_title': title, 'document_no': number, 'banner': status_banner,
        'file_name': safe_file_name(title, number),
        'signatories': signature_boxes(request, document),
        'amount_in_words': amount_in_words(document.grand_total, code),
        'totals_rows': _totals(document, code),
        'texts': [('Terms & Conditions', document.terms), ('Notes', document.notes)],
    }


# ── quotation ───────────────────────────────────────────────────────────────────────────────────

def quotation(request, q):
    from sales.quotation.models import QuotationStatus as S
    code = currency_code(q)
    ctx = _common(q, 'Quotation', q.display_no,
                  banner(q.status, q.get_status_display(), (S.APPROVED, S.PARTIALLY_CONVERTED, S.CONVERTED),
                         (S.LOST, S.REVISED, S.CANCELLED)), code, request)
    ctx.update({
        'parties': _parties(q),
        'info': {'Date': day(q.document_date), 'Valid Until': day(q.valid_until), 'Revision': q.revision,
                 'Currency': code, 'Payment Term': text(getattr(q.payment_term, 'name', None)),
                 'Customer Reference': text(q.customer_reference), 'Salesperson': text(_person(q.salesperson)),
                 'Project': text(getattr(q.project, 'project_name', None) or (str(q.project) if q.project_id else ''))},
        'tables': [_lines_table(q)],
    })
    return ctx


# ── sales order confirmation and proforma ───────────────────────────────────────────────────────

def _order_banner(order):
    from sales.sales_order.models import SalesOrderStatus as S
    return banner(order.status, order.get_status_display(),
                  (S.APPROVED, S.PARTIALLY_DELIVERED, S.DELIVERED, S.CLOSED), (S.CANCELLED,))


def sales_order(request, order):
    from sales.sales_order.utils.sales_order_service import advance_summary
    code = currency_code(order)
    ctx = _common(order, 'Sales Order Confirmation', order.order_no, _order_banner(order), code, request)
    info = {'Order Date': day(order.document_date), 'Order Type': order.get_order_type_display(),
            'Requested Date': day(getattr(order, 'requested_date', None)), 'Currency': code,
            'Payment Term': text(getattr(order.payment_term, 'name', None)),
            'Customer Reference': text(order.customer_reference),
            'Quotation': text(order.quotation.display_no if order.quotation_id else ''),
            'Salesperson': text(_person(order.salesperson))}
    if getattr(order, 'amendment_no', 0):
        info['Amendment'] = order.amendment_no
    if order.advance_percent:
        adv = advance_summary(order)
        info['Advance Requested'] = f'{rate(order.advance_percent)} = {money(adv["requested"])}'
    ctx.update({'parties': _parties(order), 'info': info, 'tables': [_lines_table(order)]})
    return ctx


def proforma(request, order):
    """Same payload as the JSON proforma (raises for an own-project order)."""
    from sales.sales_order.utils.sales_order_service import proforma as proforma_data
    data = proforma_data(order)
    code = data['currency'] or currency_code(order)
    ctx = _common(order, 'Proforma Invoice', order.order_no, _order_banner(order), code, request)
    adv = data['advance']
    totals = ctx['totals_rows']
    if adv['requested']:
        totals = totals + [('Advance requested', money(adv['requested']), False),
                           ('Advance received', money(adv['linked']), False),
                           ('Advance still due', money(adv['still_due']), True)]
    ctx.update({
        'parties': _parties(order),
        'info': {'Date': day(data['date']), 'Order No': data['order_no'], 'Currency': code,
                 'Payment Term': text(data['payment_term']), 'Customer Reference': text(order.customer_reference)},
        'tables': [_lines_table(order)], 'totals_rows': totals,
        'signatories': [], 'sign_lines': ['Authorised Signature'],
        'notes': ['This proforma is not a tax invoice. A Mushak-6.3 tax invoice is issued on delivery.'],
    })
    return ctx


# ── delivery challan / truck ticket ─────────────────────────────────────────────────────────────

def challan(request, delivery):
    from sales.delivery.models import DeliveryStatus as S
    from sales.delivery.utils.delivery_service import challan as challan_data
    data = challan_data(delivery)
    company = company_letterhead(delivery.company)
    rows = []
    for l in data['lines']:
        serials = l['serial_numbers']
        if isinstance(serials, (list, tuple)):
            serials = ', '.join(str(s) for s in serials)
        rows.append([l['line_no'], l['item'], text(l['sku']), l['uom'], qty(l['quantity']), text(l['batch']),
                     text(serials)])
    parties = [('Customer', [data['customer']['name'], f"Code: {data['customer']['code']}",
                             f"BIN: {data['customer']['bin']}" if data['customer']['bin'] else ''])]
    if delivery.ship_to_id:
        parties.append(('Deliver To', _address_lines(delivery.ship_to)))
    return {
        'company': company, 'document_title': 'Delivery Challan', 'document_no': data['delivery_no'],
        'file_name': safe_file_name('Delivery-Challan', data['delivery_no']),
        'banner': banner(delivery.status, delivery.get_status_display(), (S.DISPATCHED, S.DELIVERED),
                         (S.CANCELLED, S.REVERSED)),
        'parties': parties,
        'info': {'Date': day(data['date']), 'Sales Order': data['order_no'],
                 'Customer Reference': text(data['customer_reference']), 'From Warehouse': data['warehouse'],
                 'Vehicle No': text(data['vehicle_no']), 'Truck Ticket': text(data['ticket_no']),
                 'Driver': text(data['driver_name']), 'Driver Phone': text(data['driver_phone']),
                 'Dispatched': when(data['dispatched_at']), 'Arrived': when(data['arrived_at']),
                 'Received By': text(data['received_by'])},
        'tables': [{'title': 'Goods', 'columns': ['#', 'Item', 'SKU', 'UoM', 'Qty', 'Batch', 'Serial Numbers'],
                    'weights': [16, 150, 60, 34, 50, 60, 120], 'aligns': 'cllcrll', 'rows': rows,
                    'empty': 'This delivery has no lines.'}],
        'texts': [('Delivery Notes', getattr(delivery, 'pod_notes', '') or '')],
        'sign_lines': ['Dispatched by', 'Driver', 'Received by (name, signature, date)'],
        'notes': ['Goods received in good order and condition unless noted above.'],
    }


# ── Mushak-6.3 tax invoice ──────────────────────────────────────────────────────────────────────

def mushak(request, invoice):
    from sales.sales_invoice.models import InvoiceStatus as S
    from sales.sales_invoice.utils.invoice_service import mushak as mushak_data
    data = mushak_data(invoice)
    code = data['currency'] or currency_code(invoice)
    company = company_letterhead(invoice.company)
    seller, buyer = data['seller'], data['buyer']
    rows = [[l['line_no'], l['description'], l['uom'], qty(l['quantity']), money(l['unit_price']),
             money(l['value']), money(l['discount']), money(l['taxable_value']), rate(l['vat_rate']),
             money(l['vat']), money(l['total'])] for l in data['lines']]
    t = data['totals']
    return {
        'company': company, 'document_title': 'Tax Invoice (Mushak-6.3)', 'document_no': data['challan_no'],
        'file_name': safe_file_name('Mushak-6.3', data['invoice_no']),
        'banner': banner(invoice.status, invoice.get_status_display(), (S.POSTED,), (S.CANCELLED, S.REVERSED)),
        'landscape': True,
        'heading_lines': ["Government of the People's Republic of Bangladesh · National Board of Revenue",
                          '[See clauses (c) and (f) of Sub-Rule (1) of Rule 40]'],
        'parties': [('Seller (Registered Person)', [seller['name'], seller['address'],
                                                   f"BIN: {seller['bin']}" if seller['bin'] else 'BIN: not set']),
                    ('Buyer', [buyer['name'], buyer['address'], f"BIN: {buyer['bin']}" if buyer['bin'] else '',
                               f"TIN: {buyer['tin']}" if buyer['tin'] else ''])],
        'info': {'Invoice No': data['invoice_no'], 'Challan No': data['challan_no'],
                 'Issue Date': day(data['issue_date']), 'Issue Time': when(data['issue_time']),
                 'Delivery Destination': text(data['delivery_destination']), 'Vehicle No': text(data['vehicle_no']),
                 'Currency': code, 'Exchange Rate': text(data['exchange_rate'])},
        'tables': [{'title': 'Supplies', 'rows': rows,
                    'columns': ['#', 'Description of Goods / Services', 'Unit', 'Qty', 'Unit Price', 'Value',
                                'Discount', 'Taxable Value', 'VAT Rate', 'VAT', 'Total incl. VAT'],
                    'weights': [16, 190, 34, 52, 60, 66, 56, 70, 40, 60, 72], 'aligns': 'clcrrrrrrrr',
                    'totals': ['', 'Total', '', '', '', money(t['value']), money(t['discount']),
                               money(t['taxable_value']), '', money(t['vat']), money(t['total'])]}],
        'amount_in_words': amount_in_words(t['total'], code),
        'signatories': [],
        'sign_lines': ['Name, designation and signature of the authorised person'],
    }


# ── credit note ─────────────────────────────────────────────────────────────────────────────────

def credit_note(request, note):
    from sales.sales_return.models import NoteStatus as S
    code = currency_code(note)
    ctx = _common(note, 'Credit Note', note.note_no,
                  banner(note.status, note.get_status_display(), (S.POSTED,), (S.CANCELLED, S.REVERSED)),
                  code, request)
    invoice = note.invoice
    info = {'Date': day(note.document_date), 'Reason': note.get_reason_display(), 'Currency': code,
            'Against Invoice': text(invoice.invoice_no if invoice else 'Free-standing credit'),
            'Invoice Date': day(invoice.document_date if invoice else None),
            'VAT Challan (Mushak) No': text((invoice.vat_challan_no or invoice.invoice_no) if invoice else ''),
            'Sales Return': text(note.sales_return.return_no if note.sales_return_id else ''),
            'Customer Reference': text(note.customer_reference)}
    ctx.update({'parties': _parties(note, ship_to=False), 'info': info,
                'tables': [_lines_table(note, 'Credited Lines')]})
    return ctx



# ── customer statement ──────────────────────────────────────────────────────────────────────────

def statement(request, customer, date_from, date_to):
    from sales.receivables.utils.ar_open_items import statement as statement_data
    data = statement_data(customer, date_from, date_to)
    company = company_letterhead(customer.company)
    rows = [[day(r['date']), text(r['voucher_no']), r['type'], text(r['reference']), text(r['narration']),
             money(r['debit']) if r['debit'] else '', money(r['credit']) if r['credit'] else '',
             money(r['balance'])] for r in data['rows']]
    ledger = {'title': f'Account activity {day(date_from)} to {day(date_to)}',
              'columns': ['Date', 'Voucher', 'Type', 'Reference', 'Narration', 'Debit', 'Credit', 'Balance'],
              'weights': [48, 62, 56, 60, 130, 56, 56, 60], 'aligns': 'lllllrrr',
              'rows': [[day(date_from), '', 'Opening balance', '', '', '', '', money(data['opening'])]] + rows,
              'totals': ['', '', 'Closing balance', '', '', money(data['debits']), money(data['credits']),
                         money(data['closing'])]}
    aged = data['ageing']
    tables = [ledger]
    if aged['row']:
        labels = [b['label'] for b in aged['buckets']]
        tables.append({'title': f'Ageing of open items on {day(date_to)}', 'columns': labels + ['Total Open'],
                       'aligns': 'r' * (len(labels) + 1),
                       'rows': [[money(aged['row']['buckets'][b['key']]) for b in aged['buckets']]
                                + [money(aged['row']['total_open'])]]})
    open_rows = [[i['number'], i['kind'].replace('_', ' ').title(), day(i['date']), day(i['due_date']),
                  i['overdue_days'] if i['overdue_days'] > 0 else '', money(i['open_base'])] for i in aged['items']]
    if open_rows:
        tables.append({'title': 'Open items', 'columns': ['Document', 'Type', 'Date', 'Due', 'Days Overdue',
                                                          'Open Amount'],
                       'weights': [80, 60, 60, 60, 50, 70], 'aligns': 'llllrr', 'rows': open_rows})
    cust = data['customer']
    return {
        'company': company, 'document_title': 'Statement of Account',
        'document_no': f'{cust["code"]} · {day(date_from)} – {day(date_to)}',
        'file_name': safe_file_name('Statement', cust['code'], date_from, date_to),
        'parties': [('Customer', [cust['name'], f'Code: {cust["code"]}', cust['address'],
                                  f'BIN: {cust["bin_no"]}' if cust['bin_no'] else '',
                                  text(cust['email']) if cust['email'] else '',
                                  text(cust['phone']) if cust['phone'] else ''])],
        'info': {'Period': f'{day(date_from)} to {day(date_to)}', 'Opening Balance': money(data['opening']),
                 'Debits': money(data['debits']), 'Credits': money(data['credits']),
                 'Closing Balance': money(data['closing'])},
        'tables': tables,
        'notes': ['Amounts are in the company base currency. Please report any difference within 15 days.'],
    }


# ── payment reminder (dunning letter) ───────────────────────────────────────────────────────────

def dunning_letter(request, log):
    from sales.receivables.utils.ar_open_items import LETTER_OPENINGS, dunning_dict
    data = dunning_dict(log)
    company = company_letterhead(log.company)
    cust = data['customer']
    rows = [[i.get('number'), str(i.get('kind', '')).replace('_', ' ').title(), day(i.get('date')),
             day(i.get('due_date')), i.get('overdue_days'), money(i.get('open_base'))] for i in data['items']]
    return {
        'company': company, 'document_title': 'Payment Reminder', 'document_no': data['level_display'],
        'file_name': safe_file_name('Payment-Reminder', cust['code'], data['reminder_date']),
        'letter': {'date': day(data['reminder_date']), 'to': [cust['name'], cust['address']],
                   'subject': f"{data['level_display']}: overdue account",
                   'salutation': 'Dear Sir / Madam,', 'body': [LETTER_OPENINGS.get(log.level, ''), data['note']],
                   'closing': ['Yours faithfully,', '', '', data['created_by'] or '', f'for {company["name"]}']},
        'tables': [{'title': 'Overdue items', 'rows': rows,
                    'columns': ['Document', 'Type', 'Date', 'Due', 'Days Overdue', 'Amount Due'],
                    'weights': [80, 60, 60, 60, 50, 70], 'aligns': 'llllrr',
                    'totals': ['Total overdue', '', '', '', '', money(data['overdue_amount'])]}],
    }


# ── production order / job card ─────────────────────────────────────────────────────────────────

def production_order(request, order):
    from production.production_order.models import OrderStatus as S
    company = company_letterhead(order.company)
    item = order.item
    uom = getattr(getattr(item, 'base_uom', None), 'symbol', '') or ''
    components = [[i, c.item.name, text(c.item.sku), text(getattr(getattr(c.item, 'base_uom', None), 'symbol', '')),
                   qty(c.required_quantity), qty(c.issued_quantity), qty(c.outstanding_quantity),
                   text(c.operation_sequence), c.issue_method.title(), '']
                  for i, c in enumerate(order.components.select_related('item', 'item__base_uom'), start=1)]
    operations = [[o.sequence, o.name + (' (milestone)' if o.is_milestone else ''), o.work_center.name,
                   qty(o.setup_hours), qty(o.planned_hours), qty(o.actual_labour_hours) if o.actual_labour_hours else '',
                   qty(o.output_quantity) if o.output_quantity else '', '', '']
                  for o in order.operations.select_related('work_center')]
    outputs = [[o.get_role_display(), o.item.name, qty(o.planned_quantity), qty(o.received_quantity)]
               for o in order.outputs.select_related('item')]
    source = order.get_source_display()
    if order.sales_order_line_id:
        source = f'{source}: {order.sales_order_line.sales_order.order_no}'
    return {
        'company': company, 'document_title': 'Production Order / Job Card', 'document_no': order.order_no,
        'file_name': safe_file_name('Job-Card', order.order_no),
        'banner': banner(order.status, order.get_status_display(),
                         (S.APPROVED, S.RELEASED, S.IN_PROGRESS, S.COMPLETED, S.CLOSED), (S.CANCELLED,)),
        'info': {'Product': f'{item.name} ({item.sku})' if getattr(item, 'sku', '') else item.name,
                 'Quantity': f'{qty(order.quantity)} {uom}'.strip(),
                 'BOM': f'{order.bom.code} v{order.bom.version}',
                 'Routing': text(str(order.routing) if order.routing_id else ''),
                 'Plant Store': order.warehouse.name, 'Cost Center': order.cost_center.cost_center_name,
                 'Planned Start': day(order.planned_start), 'Planned End': day(order.planned_end),
                 'Source': source, 'Project': text(str(order.project) if order.project_id else ''),
                 'Status': order.get_status_display(), 'Received So Far': f'{qty(order.received_quantity)} {uom}'.strip(),
                 'Remarks': text(order.remarks)},
        'info_full_width': ('Remarks',),
        'tables': [
            {'title': 'Materials', 'rows': components, 'empty': 'No components.',
             'columns': ['#', 'Component', 'SKU', 'UoM', 'Required', 'Issued', 'Outstanding', 'Op', 'Issue',
                         'Checked'],
             'weights': [16, 130, 56, 30, 50, 50, 54, 24, 46, 46], 'aligns': 'cllcrrrccc'},
            {'title': 'Operations (job card)', 'rows': operations, 'empty': 'No routing operations.',
             'columns': ['Seq', 'Operation', 'Work Center', 'Setup h', 'Planned h', 'Actual h', 'Output',
                         'Operator', 'Sign-off'],
             'weights': [24, 120, 80, 40, 46, 46, 46, 66, 56], 'aligns': 'cllrrrrll'},
            {'title': 'Outputs', 'rows': outputs, 'empty': 'No outputs.',
             'columns': ['Role', 'Item', 'Planned', 'Received'], 'weights': [70, 220, 70, 70], 'aligns': 'llrr'},
        ],
        'signatories': signature_boxes(request, order),
        'sign_lines': ['Production Supervisor', 'Store Keeper', 'Quality Check'],
    }
