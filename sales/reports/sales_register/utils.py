"""
Sales Register — every posted invoice, debit note and credit note in the period, one row each.

Net (taxable value), VAT and total in base currency; credit notes negative. The tie-out compares
the net with the revenue ledger's invoice / note lines over the same window, so the register and
the P&L can be trusted together (a difference is an invoice posted in one period and reversed in
another — the register drops both, the ledger shows each in its month).
"""
from ..base import (
    FMT_DATE, FMT_MONEY, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.documents import KIND_LABELS, billing_documents, without_document

LEDGER_SOURCES = 'SALES_INVOICE,SALES_CREDIT_NOTE,SALES_DEBIT_NOTE'

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('number', 'Document', width=1.2, excel_width=22),
    column('kind_display', 'Type', width=0.8, excel_width=14),
    column('customer_name', 'Customer', width=2.0, excel_width=34),
    column('salesperson', 'Salesperson', width=1.2, excel_width=22),
    column('currency', 'Cur.', width=0.5),
    column('net', 'Net (Taxable)', FMT_MONEY, width=1.0),
    column('tax', 'VAT', FMT_MONEY, width=0.9),
    column('total', 'Total', FMT_MONEY, width=1.0, formula='={net}+{tax}'),
]


def register_rows(company, date_from, date_to, **filters):
    return without_document(billing_documents(company, date_from, date_to, **filters))


def ledger_net(company, date_from, date_to, customer=None):
    from sales.revenue.utils.revenue_ledger import query
    return sum((r['amount'] for r in query(company, date_from, date_to, source=LEDGER_SOURCES, customer=customer)),
               ZERO)


class SalesRegisterReport(BaseSalesReport):

    REPORT_NAME = 'Sales Register'
    SHEET_TITLE = 'Sales Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        salesperson = ctx.resolve_salesperson(params, company)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        kind = ctx.choice_param(params, 'document_kind', KIND_LABELS)
        rows = register_rows(company, date_from, date_to, kinds=[kind] if kind else None,
                             customer=customer, salesperson=salesperson, project=project)

        totals = {key: sum((r[key] for r in rows), ZERO) for key in ('net', 'tax', 'total')}
        invoiced = sum((r['net'] for r in rows if r['sign'] > 0), ZERO)
        credited = -sum((r['net'] for r in rows if r['sign'] < 0), ZERO)
        sections = [
            cards_section([
                card('Documents', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Billed (Net)', fmt_number(invoiced), color='info'),
                card('Credited (Net)', fmt_number(credited), color='warning'),
                card('Net Sales', fmt_number(totals['net']), color='success', excel_sum='net'),
                card('Output VAT', fmt_number(totals['tax']), color='secondary', excel_sum='tax'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'customer': customer.customer_name if customer else 'All customers',
                'document type': KIND_LABELS.get(kind, 'Invoices, debit notes and credit notes'),
                'amounts': 'Base currency; credit notes negative',
            }),
            table_section(header='Register', columns=COLUMNS, rows=rows,
                          totals={'net': 'sum', 'tax': 'sum', 'total': 'sum'},
                          empty_text='No posted sales documents in this period.'),
        ]
        if not kind and salesperson is None and project is None:
            ledger = ledger_net(company, date_from, date_to, customer)
            diff = totals['net'] - ledger
            sections.append(note_section(
                f'Revenue ledger (invoice and note lines, same period): {fmt_number(ledger)}. '
                f'Register net: {fmt_number(totals["net"])}. Difference: {fmt_number(diff)}'
                + ('' if diff == ZERO else ' — usually a document posted in one period and reversed in another.'),
                header='Tie-out to the general ledger'))
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
