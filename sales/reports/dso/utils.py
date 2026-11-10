"""
Days Sales Outstanding — how many days of billing are still unpaid.

    DSO = receivables open at the period end ÷ billed in the period × days in the period

Receivables are the ageing's open items at ``date_to`` (``ar_open_items.ageing``, before unapplied
credits); billed is the period's posted invoices and debit notes less credit notes, VAT included
(``documents.billing_documents``), since that is what the customer owes. Base currency. Per
customer and for the company; a customer billed nothing in the period has no DSO (shown blank).
"""
from decimal import Decimal

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.documents import billing_documents


def dso(open_amount, billed, days):
    if billed <= ZERO:
        return None
    return (open_amount / billed * days).quantize(Decimal('0.1'))


def dso_figures(company, date_from, date_to, customer=None):
    """(company row, [customer rows]) — also what the dashboard's DSO tile reads."""
    from sales.receivables.utils.ar_open_items import ageing
    days = (date_to - date_from).days + 1
    aged = ageing(company, date_to, customer)
    billed = {}
    for doc in billing_documents(company, date_from, date_to, customer=customer):
        name = billed.setdefault(doc['customer_id'], {'customer_name': doc['customer_name'], 'billed': ZERO})
        name['billed'] += doc['total']
    rows = {r['customer_id']: {'customer_name': r['customer_name'], 'open': r['total_open'], 'billed': ZERO}
            for r in aged['customers'] if r['total_open']}
    for customer_id, b in billed.items():
        rows.setdefault(customer_id, {'customer_name': b['customer_name'], 'open': ZERO, 'billed': ZERO})
        rows[customer_id]['billed'] = b['billed']
    for row in rows.values():
        row['dso'] = dso(row['open'], row['billed'], days)
    total_open = aged['totals']['total_open']
    total_billed = sum((r['billed'] for r in rows.values()), ZERO)
    company_row = {'open': total_open, 'billed': total_billed, 'days': days,
                   'dso': dso(total_open, total_billed, days)}
    return company_row, sorted(rows.values(), key=lambda r: (-(r['dso'] or 0), -r['open']))


class DSOReport(BaseSalesReport):

    REPORT_NAME = 'Days Sales Outstanding'
    SHEET_TITLE = 'DSO'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        date_from, date_to = ctx.date_range(params, default_days=89)
        overall, rows = dso_figures(company, date_from, date_to, customer)
        sections = [
            cards_section([
                card('DSO (days)', fmt_number(overall['dso'], 1) if overall['dso'] is not None else '—',
                     color='primary', fmt='number'),
                card('Open at Period End', fmt_number(overall['open']), color='danger', excel_sum='open'),
                card('Billed in Period', fmt_number(overall['billed']), color='info', excel_sum='billed'),
                card('Days in Period', fmt_int(overall['days']), color='secondary', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'formula': 'Open at period end ÷ billed in period × days in period',
                'billed': 'Invoices and debit notes less credit notes, VAT included, base currency',
            }),
            table_section(
                header='By customer',
                columns=[column('customer_name', 'Customer', width=2.0, excel_width=32),
                         column('open', 'Open at Period End', FMT_MONEY),
                         column('billed', 'Billed in Period', FMT_MONEY),
                         column('dso', 'DSO (days)', FMT_NUMBER, width=0.7,
                                formula=f'=IF({{billed}}=0,"",{{open}}/{{billed}}*{overall["days"]})')],
                rows=rows, totals={'open': 'sum', 'billed': 'sum'},
                empty_text='No receivables or billing in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
