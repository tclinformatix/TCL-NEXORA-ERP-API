"""
Inter-company Reconciliation (I-03) — the seller's due-from against the buyer's due-to, invoice by
bill, with the reason for every difference and the two ledger balances beside the document totals.

Figures: ``accounting.intercompany.utils.reports.reconcile``. The user must have both companies.
"""
from django.core.exceptions import ValidationError

from ..base import (
    FMT_MONEY, BaseSalesReport, breakdown_section, card, cards_section, column, fmt_date, fmt_number,
    info_section, note_section, table_section,
)


def resolve_relation(ctx, params, company):
    """The relation picked in the filter, or the company's only one; both sides must be the user's."""
    from accounting.intercompany.utils.reports import relations_for
    relations = relations_for(company, ctx.user_companies)
    wanted = params.get('intercompany_relation')
    if wanted:
        match = [r for r in relations if str(r.pk) == str(wanted)]
        if not match:
            raise ValidationError('Inter-company relation not found, or you do not have access to both companies.')
        return match[0]
    if len(relations) == 1:
        return relations[0]
    if not relations:
        return None      # nothing to reconcile: the report renders empty with a note, like any empty book
    raise ValidationError('Select an inter-company relation.')


NO_RELATION = ('This company has no inter-company relation whose two companies you can both see. Set one up in '
               'Sales ▸ Inter-company, or ask for access to the other company.')


def empty_report(company, sub_title):
    return {'company': company, 'sub_title': sub_title, 'sections': [note_section(NO_RELATION)]}


class IntercompanyReconciliationReport(BaseSalesReport):

    REPORT_NAME = 'Inter-company Reconciliation'
    SHEET_TITLE = 'IC Reconciliation'

    def build(self, params):
        from accounting.intercompany.utils.reports import reconcile
        company = self.ctx.resolve_company(params)
        relation = resolve_relation(self.ctx, params, company)
        if relation is None:
            return empty_report(company, f'As at {fmt_date(self.ctx.as_of(params))}')
        data = reconcile(relation, self.ctx.as_of(params))
        t = data.totals
        seller, buyer = relation.company.company_name, relation.buyer_company.company_name
        sections = [
            cards_section([
                card(f'Due from {buyer}', fmt_number(t['seller_due_from']), color='primary', excel_sum='seller_open'),
                card(f'Due to {seller}', fmt_number(t['buyer_due_to']), color='info', excel_sum='buyer_open'),
                card('Difference', fmt_number(t['difference']), color='danger' if t['difference'] else 'success',
                     excel_sum='difference'),
                card('Unmatched Receipts', fmt_number(t['unmatched_receipts']), color='warning'),
            ]),
            info_section({
                'relation': f'{seller} → {buyer}',
                'as at': fmt_date(data.as_of),
                'seller account': f'{relation.due_from_account.code} {relation.due_from_account.name}',
                'buyer account': f'{relation.due_to_account.code} {relation.due_to_account.name}',
                'amounts': 'Base currency; open amounts after receipts matched and payments posted by the date',
            }),
            table_section(
                header='Ledger check',
                columns=[column('side', 'Side', width=1.6), column('posted', 'Posted Vouchers', FMT_MONEY),
                         column('all', 'Incl. Awaiting Posting', FMT_MONEY), column('documents', 'Documents', FMT_MONEY)],
                rows=[{'side': f'{seller} due-from', 'posted': t['seller_ledger_posted'],
                       'all': t['seller_ledger_all'], 'documents': t['seller_due_from']},
                      {'side': f'{buyer} due-to', 'posted': t['buyer_ledger_posted'],
                       'all': t['buyer_ledger_all'], 'documents': t['buyer_due_to']}]),
        ]
        if data.reasons:
            sections.append(breakdown_section(
                header='Difference explained', rows=data.reasons,
                columns=[column('reason', 'Reason', width=2.4), column('amount', 'Amount', FMT_MONEY)]))
        sections.append(table_section(
            header='Invoice against bill',
            columns=[column('invoice_no', 'Invoice', width=1.1), column('invoice_date', 'Date', 'date', width=0.8),
                     column('invoice_total', 'Invoiced', FMT_MONEY), column('seller_open', 'Seller Open', FMT_MONEY),
                     column('bill_no', 'Bill', width=1.1), column('bill_status', 'Bill Status', width=0.8),
                     column('buyer_open', 'Buyer Open', FMT_MONEY),
                     column('difference', 'Difference', FMT_MONEY, formula='={seller_open}-{buyer_open}'),
                     column('reason', 'Reason', width=2.4, excel_width=48)],
            rows=data.rows, totals={k: 'sum' for k in ('invoice_total', 'seller_open', 'buyer_open', 'difference')},
            empty_text='No inter-company invoices by this date.'))
        if data.returns:
            sections.append(table_section(
                header='Buyer returns and price claims',
                columns=[column('debit_note_no', 'Buyer Debit Note', width=1.2),
                         column('debit_note_date', 'Date', 'date', width=0.8),
                         column('reason_type', 'Type', width=0.9),
                         column('buyer_credit', 'Buyer Credit', FMT_MONEY),
                         column('return_no', 'Seller Return', width=1.1), column('return_status', 'Status', width=0.7),
                         column('note_no', 'Seller Credit Note', width=1.1), column('note_status', 'Status', width=0.7),
                         column('seller_credit', 'Seller Credit', FMT_MONEY),
                         column('difference', 'Difference', FMT_MONEY, formula='={buyer_credit}-{seller_credit}'),
                         column('reason', 'Reason', width=2.4, excel_width=48)],
                rows=data.returns, totals={k: 'sum' for k in ('buyer_credit', 'seller_credit', 'difference')}))
        if data.credits:
            sections.append(table_section(
                header='Credits not used yet',
                columns=[column('company', 'Company', width=1.4), column('number', 'Document', width=1.1),
                         column('date', 'Date', 'date', width=0.8), column('amount', 'Credit', FMT_MONEY),
                         column('reason', 'What it is', width=2.4, excel_width=48)],
                rows=data.credits))      # one credit seen from both sides: a total would double it
        if data.receipts:
            sections.append(table_section(
                header='Receipts from the buyer not matched yet',
                columns=[column('number', 'Receipt', width=1.1), column('date', 'Date', 'date', width=0.8),
                         column('amount', 'Unmatched', FMT_MONEY), column('reason', 'Effect', width=2.4)],
                rows=data.receipts, totals={'amount': 'sum'}))
        sections.append(note_section(
            'Seller Open and Buyer Open should agree. A difference is either timing (goods, cash or a return\'s '
            'credit in transit, a bill not booked yet) or a real mismatch to correct. Ledger figures "incl. awaiting posting" '
            'count vouchers still in the Finance queue.'))
        return {'company': company, 'sub_title': f'{seller} → {buyer} · as at {fmt_date(data.as_of)}',
                'sections': sections}
