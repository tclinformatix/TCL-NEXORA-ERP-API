"""
Credit & Debit Note Register — every credit note and debit note raised in the period, any status,
with its reason, the invoice it adjusts, value, and how much of it is applied / still open.

Base currency. A credit note's "open" is the credit still to be set against invoices; a debit
note's is what the customer still owes on it.
"""
from ..base import (
    FMT_DATE, FMT_MONEY, BaseSalesReport, ZERO,
    breakdown_section, card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.documents import _m

KINDS = {'credit_note': 'Credit note', 'debit_note': 'Debit note'}

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('number', 'Note No', width=1.1, excel_width=20),
    column('kind_display', 'Type', width=0.8, excel_width=12),
    column('customer_name', 'Customer', width=1.8, excel_width=30),
    column('invoice', 'Against Invoice', width=1.1, excel_width=20),
    column('reason', 'Reason', width=1.1, excel_width=20),
    column('status', 'Status', width=0.8, excel_width=14),
    column('net', 'Net', FMT_MONEY, width=0.9),
    column('tax', 'VAT', FMT_MONEY, width=0.8),
    column('total', 'Total', FMT_MONEY, width=0.9, formula='={net}+{tax}'),
    column('applied', 'Applied / Settled', FMT_MONEY, width=0.9),
    column('open', 'Open', FMT_MONEY, width=0.9),
]


def note_rows(company, date_from, date_to, kind=None, customer=None, status=None):
    from sales.sales_return.models import CreditNote, DebitNote, NoteStatus
    rows = []
    for key, model in (('credit_note', CreditNote), ('debit_note', DebitNote)):
        if kind and kind != key:
            continue
        qs = model.objects.filter(company=company, document_date__gte=date_from, document_date__lte=date_to)
        if customer is not None:
            qs = qs.filter(customer=customer)
        if status:
            qs = qs.filter(status=status)
        for note in qs.select_related('customer', 'invoice'):
            rate = note.exchange_rate or 1
            posted = note.status == NoteStatus.POSTED
            applied = note.applied_amount if key == 'credit_note' else note.settled_amount
            rows.append({
                'kind': key, 'kind_display': KINDS[key], 'id': str(note.pk), 'number': note.note_no,
                'date': note.document_date, 'customer_name': note.customer.customer_name,
                'invoice': getattr(note.invoice, 'invoice_no', '') or '',
                'reason': note.get_reason_display(), 'status': note.get_status_display(), 'posted': posted,
                'net': _m(note.net_amount * rate), 'tax': _m(note.tax_amount * rate),
                'total': _m(note.grand_total * rate), 'applied': _m(applied * rate),
                'open': _m(max(ZERO, note.grand_total - applied) * rate) if posted else ZERO,
            })
    return sorted(rows, key=lambda r: (r['date'], r['number']))


class NoteRegisterReport(BaseSalesReport):

    REPORT_NAME = 'Credit & Debit Note Register'
    SHEET_TITLE = 'Note Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        from sales.sales_return.models import NoteStatus
        kind = ctx.choice_param(params, 'note_kind', KINDS)
        status = ctx.choice_param(params, 'note_status', NoteStatus.values)
        rows = note_rows(company, date_from, date_to, kind, customer, status)

        posted = [r for r in rows if r['posted']]
        credit = sum((r['total'] for r in posted if r['kind'] == 'credit_note'), ZERO)
        debit = sum((r['total'] for r in posted if r['kind'] == 'debit_note'), ZERO)
        by_reason = {}
        for row in posted:
            group = by_reason.setdefault((row['kind_display'], row['reason']), {
                'kind_display': row['kind_display'], 'reason': row['reason'], 'count': 0, 'total': ZERO})
            group['count'] += 1
            group['total'] += row['total']
        sections = [
            cards_section([
                card('Notes', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Credit Notes (Posted)', fmt_number(credit), color='warning'),
                card('Debit Notes (Posted)', fmt_number(debit), color='info'),
                card('Still Open', fmt_number(sum((r['open'] for r in rows), ZERO)), color='danger', excel_sum='open'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'customer': customer.customer_name if customer else 'All customers',
                'amounts': 'Base currency',
            }),
            breakdown_section(
                header='Posted notes by reason',
                rows=sorted(by_reason.values(), key=lambda g: -g['total']),
                columns=[column('kind_display', 'Type', width=0.8), column('reason', 'Reason', width=1.6),
                         column('count', 'Notes', 'int', width=0.6), column('total', 'Total', FMT_MONEY)],
                empty_text='No posted notes in this period.'),
            table_section(header='Notes', columns=COLUMNS, rows=rows,
                          totals={'net': 'sum', 'tax': 'sum', 'total': 'sum', 'applied': 'sum', 'open': 'sum'},
                          empty_text='No credit or debit notes in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
