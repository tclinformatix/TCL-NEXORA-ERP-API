"""
AR Ageing — what each customer owes at the as-at date, by days past due, with the unapplied
credits (receipt money, credit notes) beside it.

The figures are Collections' own (``sales.receivables.utils.ar_open_items.ageing``): open invoices,
debit notes and customer-tagged IPCs, aged by due date, in base currency.
"""
from ..base import (
    FMT_INT, FMT_MONEY, BaseSalesReport,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_number, info_section, table_section,
)


def bucket_columns(buckets):
    return [column(b['key'], b['label'], FMT_MONEY, width=0.8) for b in buckets]


class ARAgeingReport(BaseSalesReport):

    REPORT_NAME = 'AR Ageing'
    SHEET_TITLE = 'AR Ageing'

    def build(self, params):
        from sales.receivables.utils.ar_open_items import ageing
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        as_of = ctx.as_of(params)
        data = ageing(company, as_of, customer)
        buckets = data['buckets']
        rows = [{'customer_name': r['customer_name'], **r['buckets'], 'total_open': r['total_open'],
                 'credits': r['credits'], 'net': r['net'], 'oldest_overdue_days': r['oldest_overdue_days']}
                for r in data['customers']]
        totals = data['totals']
        bucket_rows = [{'label': b['label'], 'amount': totals['buckets'][b['key']]} for b in buckets]
        sum_keys = [b['key'] for b in buckets] + ['total_open', 'credits', 'net']
        sections = [
            cards_section([
                card('Total Open', fmt_number(totals['total_open']), color='primary', excel_sum='total_open'),
                card('Overdue', fmt_number(totals['overdue']), color='danger'),
                card('Unapplied Credits', fmt_number(totals['credits']), color='warning', excel_sum='credits'),
                card('Net Receivable', fmt_number(totals['net']), color='success', excel_sum='net'),
            ]),
            info_section({
                'company': company.company_name,
                'as at': fmt_date(data['as_of']),
                'customer': customer.customer_name if customer else 'All customers',
                'aged by': 'Days past the due date; base currency',
            }),
            breakdown_section(
                header='Open amount by age', rows=bucket_rows,
                columns=[column('label', 'Age', width=1.4), column('amount', 'Open', FMT_MONEY)],
                chart=chart('bar', 'label', 'amount', title='Ageing'), share_column='amount'),
            table_section(
                header='By customer',
                columns=[column('customer_name', 'Customer', width=2.0, excel_width=32)] + bucket_columns(buckets) + [
                    column('total_open', 'Total Open', FMT_MONEY, width=0.9),
                    column('credits', 'Credits', FMT_MONEY, width=0.8),
                    column('net', 'Net', FMT_MONEY, width=0.9, formula='={total_open}-{credits}'),
                    column('oldest_overdue_days', 'Oldest (days)', FMT_INT, width=0.6)],
                rows=rows, totals={k: 'sum' for k in sum_keys}, empty_text='Nothing is owed.'),
        ]
        if customer is not None and data['items']:
            sections.append(table_section(
                header='Open items',
                columns=[column('number', 'Document', width=1.1), column('kind', 'Kind', width=0.7),
                         column('date', 'Date', 'date', width=0.8), column('due_date', 'Due', 'date', width=0.8),
                         column('overdue_days', 'Days Overdue', FMT_INT, width=0.6),
                         column('currency', 'Cur.', width=0.5), column('open', 'Open', FMT_MONEY),
                         column('open_base', 'Open (Base)', FMT_MONEY)],
                rows=data['items'], totals={'open_base': 'sum'}))
        return {'company': company, 'sub_title': f'As at {fmt_date(data["as_of"])}', 'sections': sections}

