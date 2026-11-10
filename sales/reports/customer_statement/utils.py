"""
Customer Statement of Account — per customer: balance brought forward, every voucher on the
customer's receivable and advance accounts in the period with a running balance, and the closing
balance (``sales.receivables.utils.ar_open_items.statement``, read off the general ledger).

Tie-out: the closing balance should equal the ageing's net receivable at the period end (open
items less unapplied credits). A difference is usually a voucher still with Finance or a manual
journal on the customer's account that no document knows about.
"""
from ..base import (
    FMT_DATE, FMT_MONEY, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, group_row, info_section, subtotal_row,
    table_section,
)

MAX_CUSTOMERS = 200

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('voucher_no', 'Voucher', width=1.1, excel_width=20),
    column('type', 'Type', width=0.9, excel_width=16),
    column('reference', 'Reference', width=1.2, excel_width=22),
    column('narration', 'Narration', width=2.2, excel_width=44),
    column('debit', 'Charges', FMT_MONEY, width=0.9),
    column('credit', 'Payments / Credits', FMT_MONEY, width=0.9),
    column('balance', 'Balance', FMT_MONEY, width=1.0),
]


class CustomerStatementReport(BaseSalesReport):

    REPORT_NAME = 'Customer Statement of Account'
    SHEET_TITLE = 'Customer Statement'

    def build(self, params):
        from sales.receivables.utils.ar_open_items import _customers, statement
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)
        customers = [customer] if customer else _customers(company)[:MAX_CUSTOMERS]

        rows, summary = [], []
        totals = {'opening': ZERO, 'debit': ZERO, 'credit': ZERO, 'closing': ZERO}
        for party in customers:
            result = statement(party, date_from, date_to)
            if not result['rows'] and result['opening'] == ZERO:
                continue
            rows.append(group_row(party.customer_name, level=0))
            rows.append({'date': date_from, 'voucher_no': '', 'type': 'Brought forward', 'reference': '',
                         'narration': f'Balance at {fmt_date(date_from)}', 'debit': None, 'credit': None,
                         'balance': result['opening']})
            rows.extend(result['rows'])
            rows.append(subtotal_row(f'{party.customer_name} — closing', {
                'debit': result['debits'], 'credit': result['credits'], 'balance': result['closing']}))
            aged = result['ageing']['row']
            net = aged['net'] if aged else ZERO
            summary.append({'customer_name': party.customer_name, 'opening': result['opening'],
                            'debit': result['debits'], 'credit': result['credits'], 'closing': result['closing'],
                            'ageing_net': net, 'difference': result['closing'] - net})
            for key in totals:
                totals[key] += summary[-1][key]

        sections = [
            cards_section([
                card('Customers', fmt_int(len(summary)), color='primary', fmt='int'),
                card('Brought Forward', fmt_number(totals['opening']), color='secondary'),
                card('Charged in Period', fmt_number(totals['debit']), color='info'),
                card('Paid / Credited in Period', fmt_number(totals['credit']), color='success'),
                card('Closing Balance', fmt_number(totals['closing']), color='danger'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'customer': customer.customer_name if customer else 'All customers with activity',
                'balance': 'Positive = the customer owes us; negative = we hold the customer\'s money',
            }),
            table_section(
                header='Tie-out — statement vs ageing',
                columns=[column('customer_name', 'Customer', width=1.8, excel_width=30),
                         column('opening', 'Brought Forward', FMT_MONEY), column('debit', 'Charges', FMT_MONEY),
                         column('credit', 'Payments / Credits', FMT_MONEY),
                         column('closing', 'Closing (Statement)', FMT_MONEY),
                         column('ageing_net', 'Ageing Net', FMT_MONEY),
                         column('difference', 'Difference', FMT_MONEY, formula='={closing}-{ageing_net}')],
                rows=summary, totals={'opening': 'sum', 'debit': 'sum', 'credit': 'sum', 'closing': 'sum',
                                      'ageing_net': 'sum', 'difference': 'sum'},
                empty_text='No customer activity in this period.'),
            table_section(header='Statement', columns=COLUMNS, rows=rows, grouped=True,
                          empty_text='No customer activity in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
