"""
Inter-company Elimination (I-04) — what a consolidator removes for the period: IC revenue against
the buyer's purchase cost, the due-to / due-from balances, and an estimate of the seller's margin
still in the buyer's stock. Read-only: the entries are proposed, never posted.

Figures: ``accounting.intercompany.utils.reports.eliminate``. The user must have both companies.
"""
from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseSalesReport, card, cards_section, column, fmt_date, fmt_number,
    info_section, note_section, table_section,
)
from ..intercompany_reconciliation.utils import empty_report, resolve_relation


class IntercompanyEliminationReport(BaseSalesReport):

    REPORT_NAME = 'Inter-company Elimination'
    SHEET_TITLE = 'IC Elimination'

    def build(self, params):
        from accounting.intercompany.utils.reports import eliminate
        company = self.ctx.resolve_company(params)
        relation = resolve_relation(self.ctx, params, company)
        date_from, date_to = self.ctx.date_range(params, default_days=90)
        if relation is None:
            return empty_report(company, f'{fmt_date(date_from)} – {fmt_date(date_to)}')
        data = eliminate(relation, date_from, date_to)
        t = data.totals
        seller, buyer = relation.company.company_name, relation.buyer_company.company_name
        sections = [
            cards_section([
                card('IC Revenue', fmt_number(t['revenue']), color='primary', excel_sum='revenue'),
                card('IC Margin', fmt_number(t['margin']), color='success', excel_sum='margin'),
                card('Balances to Offset', fmt_number(min(t['due_from'], t['due_to'])), color='info'),
                card('Unrealised Profit (est.)', fmt_number(t['unrealised']), color='warning'),
            ]),
            info_section({
                'relation': f'{seller} → {buyer}',
                'period': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'balances at': fmt_date(date_to),
                'amounts': 'Base currency, before VAT (VAT is real tax and is not eliminated)',
            }),
            table_section(
                header='Proposed elimination entries',
                columns=[column('step', 'Step', FMT_INT, width=0.4), column('company', 'Company Figure', width=1.4),
                         column('account', 'Account', width=2.0, excel_width=40),
                         column('debit', 'Debit', FMT_MONEY), column('credit', 'Credit', FMT_MONEY),
                         column('note', 'Why', width=2.2, excel_width=44)],
                rows=data.entries, totals={'debit': 'sum', 'credit': 'sum'},
                empty_text='Nothing to eliminate in this period.'),
            table_section(
                header='Inter-company sales in the period',
                columns=[column('invoice_no', 'Invoice', width=1.1), column('invoice_date', 'Date', 'date', width=0.8),
                         column('revenue', 'Revenue', FMT_MONEY), column('cost', 'Seller Cost', FMT_MONEY),
                         column('margin', 'Margin', FMT_MONEY, formula='={revenue}-{cost}'),
                         column('bill_no', 'Buyer Bill', width=1.1), column('bill_status', 'Bill Status', width=0.8),
                         column('purchases', 'Buyer Cost', FMT_MONEY),
                         column('timing', 'Not Yet Booked', FMT_MONEY, formula='={revenue}-{purchases}')],
                rows=data.invoices,
                totals={k: 'sum' for k in ('revenue', 'cost', 'margin', 'purchases', 'timing')},
                empty_text='No inter-company invoices in this period.'),
        ]
        if data.returns:
            sections.append(table_section(
                header='Returns and price claims in the period',
                columns=[column('debit_note_no', 'Buyer Debit Note', width=1.2),
                         column('debit_note_date', 'Date', 'date', width=0.8), column('reason_type', 'Type', width=0.9),
                         column('note_no', 'Seller Credit Note', width=1.1),
                         column('revenue', 'Revenue', FMT_MONEY), column('cost', 'Seller Cost', FMT_MONEY),
                         column('margin', 'Margin', FMT_MONEY, formula='={revenue}-{cost}'),
                         column('purchases', 'Buyer Cost', FMT_MONEY),
                         column('timing', 'Not Yet Booked', FMT_MONEY, formula='={revenue}-{purchases}')],
                rows=data.returns, totals={k: 'sum' for k in ('revenue', 'cost', 'margin', 'purchases', 'timing')}))
        if data.unrealised:
            sections.append(table_section(
                header=f'Unrealised profit in {buyer} stock at {fmt_date(date_to)} (estimate)',
                columns=[column('item', 'Item', width=1.8), column('sku', 'SKU', width=0.9),
                         column('received', 'Received from IC', FMT_NUMBER), column('on_hand', 'On Hand', FMT_NUMBER),
                         column('held', 'IC Stock Held', FMT_NUMBER),
                         column('margin_per_unit', 'Seller Margin / Unit', FMT_MONEY),
                         column('unrealised', 'Unrealised', FMT_MONEY),
                         column('note', 'Note', width=1.8, excel_width=36)],
                rows=data.unrealised, totals={'unrealised': 'sum'}))
        sections.append(note_section(
            'Step 1 removes sales between the two companies; step 2 offsets what they owe each other (reconcile '
            'any difference first); step 3 defers the margin on goods the buyer still holds. Unrealised profit is '
            'an estimate: IC stock is assumed to be used last, at the seller\'s average IC margin per unit. A loss on an IC sale is not deferred (it may indicate '
            'impairment). These entries belong in the consolidation workings, not in either company\'s books.'))
        return {'company': company,
                'sub_title': f'{seller} → {buyer} · {fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
