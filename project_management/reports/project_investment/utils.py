"""
A4 — Investment & Funding Position.

How much has gone into the project against how much has come back out of it.

"Investment" on a construction project is not one number in one table, so this
report assembles it from the five places money actually leaves: WIP capitalised,
advances paid out, cheques issued, purchase commitments entered into, and
subcontractor bills certified. Against it sits what has come back: value
certified to the client, collections against it, and cheques received.

Deliberately *not* a cash-flow statement — see the Project Cash Flow report for
period-by-period movement. This one is a position as at a date, answering "what
is our exposure on this project right now".
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO, breakdown_section, card,
    cards_section, chart, column, dec, fmt_date, fmt_number,
    info_section, note_section, pct, project_scope, table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('flow', 'Direction', width=0.8, align='center', excel_width=12),
    column('source', 'Source', width=2.2, excel_width=34),
    column('basis', 'Basis', width=2.4, excel_width=38),
    column('count', 'Records', FMT_INT, width=0.8),
    column('amount', 'Amount', FMT_MONEY, width=1.4),
]

OUT, IN = 'Out', 'In'


class ProjectInvestmentReport(BaseProjectReport):

    REPORT_NAME = 'Investment & Funding Position'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Investment Position'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-investment'))
        contract = ctx.resolve_contract(params, company, project)

        rows = []

        # ── money out ───────────────────────────────────────────────────────
        balances = project_scope.wip_balances(company, project)
        wip_capitalised = sum((dec(b.capitalized_base) for b in balances), ZERO)
        wip_relieved = sum((dec(b.relieved_base) for b in balances), ZERO)
        rows.append(self._row(OUT, 'Work in Progress capitalised',
                              'Cost capitalised into WIP to date', balances.count(),
                              wip_capitalised))

        advances = project_scope.advances(company, project)
        advance_paid = sum((dec(a.advance_amount) for a in advances), ZERO)
        advance_outstanding = sum((dec(a.balance) for a in advances), ZERO)
        rows.append(self._row(OUT, 'Advances paid',
                              'Mobilisation and other advances issued', advances.count(),
                              advance_paid))

        cheques = project_scope.cheques(company, project, date_from, date_to).filter(
            direction='ISSUED')
        cheque_total = sum((dec(c.amount) for c in cheques), ZERO)
        rows.append(self._row(OUT, 'Cheques issued',
                              'Outgoing cheques tagged directly to the project',
                              cheques.count(), cheque_total))

        pos = project_scope.purchase_orders(company, project, date_from, date_to)
        po_lines = project_scope.purchase_order_lines(company, project,
                                                      date_from=date_from, date_to=date_to)
        po_total = sum((dec(line.line_total) for line in po_lines), ZERO)
        rows.append(self._row(OUT, 'Purchase commitments',
                              'Ordered value on approved purchase orders', pos.count(),
                              po_total))

        ra_bills = project_scope.subcontractor_ra_bills(
            company, project, date_from, date_to)
        ra_total = sum((dec(b.net_payable_amount) for b in ra_bills), ZERO)
        rows.append(self._row(OUT, 'Subcontractor bills',
                              'Net payable certified on RA bills', ra_bills.count(),
                              ra_total))

        # ── money in ────────────────────────────────────────────────────────
        ipcs = project_scope.ipcs(company, project, date_from, date_to)
        if contract is not None:
            ipcs = ipcs.filter(contract=contract)
        certified = sum((dec(i.net_certified_amount) for i in ipcs), ZERO)
        rows.append(self._row(IN, 'Certified to client',
                              'Net certified on interim payment certificates',
                              ipcs.count(), certified))

        received = sum((dec(i.net_certified_amount) for i in ipcs
                        if i.status == 'received'), ZERO)
        rows.append(self._row(IN, 'Collected from client',
                              'Certificates marked received',
                              sum(1 for i in ipcs if i.status == 'received'), received))

        incoming_cheques = project_scope.cheques(
            company, project, date_from, date_to).filter(direction='RECEIVED')
        incoming_total = sum((dec(c.amount) for c in incoming_cheques), ZERO)
        rows.append(self._row(IN, 'Cheques received',
                              'Incoming cheques tagged to the project',
                              incoming_cheques.count(), incoming_total))

        total_out = sum((r['amount'] for r in rows if r['flow'] == OUT), ZERO)
        total_in = sum((r['amount'] for r in rows if r['flow'] == IN), ZERO)
        net_exposure = total_out - total_in

        contracts = project_scope.contracts(company, project)
        contract_value = sum((dec(c.contract_value) for c in contracts), ZERO)

        summary = [{'flow': OUT, 'amount': total_out}, {'flow': IN, 'amount': total_in}]

        sections = [
            cards_section([
                card('Total Invested (Out)', fmt_number(total_out), color='warning'),
                card('Returned (In)', fmt_number(total_in), color='success'),
                card('Net Exposure', fmt_number(net_exposure),
                     color='danger' if net_exposure > ZERO else 'success'),
                card('WIP Balance', fmt_number(wip_capitalised - wip_relieved), color='info'),
                card('Advance Outstanding', fmt_number(advance_outstanding), color='primary'),
                card('Recovery of Contract Value', fmt_number(pct(total_in, contract_value)),
                     color='info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'contract': contract.contract_no if contract else 'All contracts',
                'contract_value': fmt_number(contract_value),
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            }),
            breakdown_section(
                header='In against Out',
                rows=summary,
                columns=[
                    column('flow', 'Direction', width=1.2, excel_width=18),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'flow', 'amount', title='Money In vs Money Out'),
                totals={'amount': 'sum'},
            ),
            breakdown_section(
                header='Where the Investment Sits',
                rows=[r for r in rows if r['flow'] == OUT and r['amount'] != ZERO],
                columns=[
                    column('source', 'Source', width=2.0, excel_width=32),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('donut', 'source', 'amount', title='Investment Mix'),
                share_column='amount',
                totals={'amount': 'sum'},
                empty_text='Nothing has been invested in this project yet.',
            ),
            table_section(
                header='Investment & Funding — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'count': 'sum'},
                empty_text='No investment or funding movement for this project.',
            ),
            note_section(
                'Money out is assembled from the five places it actually leaves — WIP '
                'capitalisation, advances, outgoing cheques, purchase commitments and '
                'subcontractor bills — so the lines are complementary views of exposure, '
                'not a single ledger; they overlap where a purchase order later becomes a '
                'WIP capitalisation, and the total is therefore an exposure ceiling rather '
                'than a cash figure. For cash actually paid, read the Project Cost Ledger '
                'or the Cash Flow report.',
                header='How to read the total',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — as at {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _row(flow, source, basis, count, amount):
        return {'flow': flow, 'source': source, 'basis': basis,
                'count': count, 'amount': amount}
