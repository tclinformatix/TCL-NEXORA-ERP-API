"""
A1 — Project Profit & Loss.

Revenue against cost for one project, and the margin between them.

Basis
-----
**Revenue** is taken from the percentage-of-completion engine
(``RevenueRecognitionRun.recognised_revenue_to_date``) when a posted run exists,
because that is the number the GL was posted from and the one the statutory
accounts use. When no run exists the report falls back to certified value
(``InterimPaymentCertificate.net_certified_amount``) and says so in the summary,
rather than silently reporting zero revenue for a project that has plainly
billed.

**Cost** is always the general ledger — every posted journal line reaching the
project through its cost centers, on accounts of an expense/expenditure type.
Never the budget, never the WIP balance: those answer different questions, and
mixing them is how a P&L stops tying to the trial balance.

Because both figures come from the same ``project_scope`` helpers the cost total
here is identical to the Project Cost Ledger's grand total and to the sum of the
Project Cost Summary's categories over the same window — the tie-out the
verification steps check.
"""


from ..base import (
    COST_ACCOUNT_TYPES, FMT_MONEY, FMT_PERCENT, REVENUE_ACCOUNT_TYPES,
    BaseProjectReport, ZERO, breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_number, fmt_percent, gl_totals, group_row, info_section,
    note_section, pct, project_scope, subtotal_row, table_section, by_account,
    dec,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('account_code', 'Account Code', width=0.9, excel_width=16),
    column('account_name', 'Account', width=2.2, excel_width=34),
    column('account_type', 'Type', width=0.9, align='center', excel_width=14),
    column('debit', 'Debit', FMT_MONEY, width=1.1),
    column('credit', 'Credit', FMT_MONEY, width=1.1),
    column('amount', 'Amount', FMT_MONEY, width=1.2),
    column('share', 'Share', FMT_PERCENT, width=0.8,
           formula='=IF(SUM({@amount})=0,0,{amount}/SUM({@amount})*100)'),
]


class ProjectPnLReport(BaseProjectReport):

    REPORT_NAME = 'Project Profit & Loss'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Project P&L'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=window_days('project-pnl'))
        contract = ctx.resolve_contract(params, company, project)
        cost_center = ctx.resolve_cost_center(params, company, project)
        include_unposted = ctx.include_unposted(params)

        # ── revenue ─────────────────────────────────────────────────────────
        run = project_scope.revenue_runs(company, project, as_of=date_to).first()
        ipc_total = ZERO
        ipcs = project_scope.ipcs(company, project, date_from, date_to)
        if contract is not None:
            ipcs = ipcs.filter(contract=contract)
        for ipc in ipcs:
            ipc_total += dec(ipc.net_certified_amount)

        if run is not None:
            revenue = dec(run.recognised_revenue_to_date)
            revenue_basis = f'Percentage of completion — run {run.run_no} as at {fmt_date(run.as_of_date)}'
        else:
            revenue = ipc_total
            revenue_basis = 'Certified value (no posted revenue-recognition run exists yet)'

        contracts = project_scope.contracts(company, project)
        if contract is not None:
            contracts = contracts.filter(pk=contract.pk)
        contract_value = sum((dec(c.contract_value) for c in contracts), ZERO)
        vo_impact = sum((dec(v.contract_value_impact)
                         for v in project_scope.variation_orders(company, project)), ZERO)
        revised_value = contract_value + vo_impact

        # ── cost ────────────────────────────────────────────────────────────
        cost_lines = project_scope.gl_lines(
            company, project, date_from, date_to, cost_center=cost_center,
            account_types=COST_ACCOUNT_TYPES, include_unposted=include_unposted)
        _, _, cost = gl_totals(cost_lines)
        cost_rows = by_account(cost_lines, natural='debit')

        revenue_lines = project_scope.gl_lines(
            company, project, date_from, date_to, cost_center=cost_center,
            account_types=REVENUE_ACCOUNT_TYPES, include_unposted=include_unposted)
        revenue_rows = by_account(revenue_lines, natural='credit')
        gl_revenue = sum((r['amount'] for r in revenue_rows), ZERO)

        margin = revenue - cost
        margin_pct = pct(margin, revenue)

        # ── detail: revenue band, then cost band ────────────────────────────
        rows = []
        if revenue_rows:
            rows.append(group_row('Revenue', level=0))
            rows.extend(self._with_share(revenue_rows, gl_revenue))
            rows.append(subtotal_row('Total Revenue (GL)', {'amount': gl_revenue}, level=0))
        rows.append(group_row('Cost', level=0))
        rows.extend(self._with_share(cost_rows, cost))
        rows.append(subtotal_row('Total Cost', {'amount': cost}, level=0))
        rows.append(subtotal_row('Gross Margin', {'amount': gl_revenue - cost},
                                 level=0, grand=True))

        summary = [
            {'label': 'Contract Value', 'amount': contract_value},
            {'label': 'Variation Orders (approved)', 'amount': vo_impact},
            {'label': 'Revised Contract Value', 'amount': revised_value},
            {'label': 'Certified to Date (IPC)', 'amount': ipc_total},
            {'label': 'Revenue Recognised', 'amount': revenue},
            {'label': 'Cost Incurred', 'amount': cost},
            {'label': 'Gross Margin', 'amount': margin},
        ]

        sections = [
            cards_section([
                card('Revised Contract Value', fmt_number(revised_value), color='primary'),
                card('Revenue Recognised', fmt_number(revenue), color='info'),
                card('Cost Incurred', fmt_number(cost), color='warning', excel_sum='amount'),
                card('Gross Margin', fmt_number(margin),
                     color='success' if margin >= ZERO else 'danger'),
                card('Margin %', fmt_percent(margin_pct),
                     color='success' if margin_pct >= ZERO else 'danger', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'contract': contract.contract_no if contract else 'All contracts',
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'revenue_basis': revenue_basis,
                'voucher_basis': 'Posted and unposted' if include_unposted else 'Posted vouchers only',
            }),
            breakdown_section(
                header='Revenue against Cost',
                rows=summary,
                columns=[
                    column('label', 'Measure', width=2.0, excel_width=32),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'label', 'amount', title='Revenue vs Cost'),
            ),
            self._cost_mix(cost_rows, cost),
            table_section(
                header='Profit & Loss — Account Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'debit': 'sum', 'credit': 'sum'},
                grouped=True,
                serial=False,
                empty_text='No posted journal line reaches this project for the selected period.',
            ),
            note_section(
                'Revenue is the percentage-of-completion figure the ledger was posted from '
                'where a posted revenue-recognition run exists, and certified value '
                'otherwise — the basis actually used is stated in the parameters above. '
                'Cost is always the general ledger, reached through the project\'s cost '
                'centers, so this statement ties to the trial balance and to the Project '
                'Cost Ledger for the same period. Budget and WIP figures are deliberately '
                'excluded: they answer different questions and would not tie.',
                header='Basis of preparation',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _with_share(rows, total):
        return [{**row, 'share': pct(row['amount'], total)} for row in rows]

    @staticmethod
    def _cost_mix(cost_rows, total):
        by_type = {}
        for row in cost_rows:
            key = row['account_type'] or '—'
            by_type[key] = by_type.get(key, ZERO) + row['amount']
        rows = [{'account_type': key, 'amount': value}
                for key, value in sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)]
        return breakdown_section(
            header='Cost by Account Type',
            rows=rows,
            columns=[
                column('account_type', 'Account Type', width=1.6, excel_width=26),
                column('amount', 'Amount', FMT_MONEY, width=1.3),
            ],
            chart=chart('donut', 'account_type', 'amount', title='Cost Mix'),
            share_column='amount',
            totals={'amount': 'sum'},
            empty_text='No cost booked for this period.',
        )
