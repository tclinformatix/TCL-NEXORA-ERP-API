"""
A3 — Project Cost Summary.

The cost ledger aggregated three ways — by account, by account type and by cost
center — each with its share of the total. Same source as the ledger
(``project_scope.gl_lines``), so the grand total here equals that register's, and
equals the cost line of the Project P&L for the same window.

The detail table is the by-account view because that is the one that pareto-ranks
usefully: on a construction project a handful of accounts carry most of the
spend, and seeing which is the point of the report.
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO,
    breakdown_section, by_account, by_account_type, by_cost_center, card,
    cards_section, chart, column, dec, fmt_date, fmt_int, fmt_number, gl_totals,
    info_section, note_section, pct, project_scope, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('account_code', 'Account Code', width=0.9, excel_width=16),
    column('account_name', 'Account', width=2.4, excel_width=36),
    column('account_type', 'Type', width=1.0, align='center', excel_width=16),
    column('debit', 'Debit', FMT_MONEY, width=1.2),
    column('credit', 'Credit', FMT_MONEY, width=1.2),
    column('amount', 'Net Cost', FMT_MONEY, width=1.3, formula='={debit}-{credit}'),
    column('share', 'Share', FMT_PERCENT, width=0.9,
           formula='=IF(SUM({@amount})=0,0,{amount}/SUM({@amount})*100)'),
]


class ProjectCostSummaryReport(BaseProjectReport):

    REPORT_NAME = 'Project Cost Summary'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Cost Summary'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-cost-summary'))
        cost_center = ctx.resolve_cost_center(params, company, project)
        account_types = ctx.resolve_account_types(params) or list(COST_ACCOUNT_TYPES)
        include_unposted = ctx.include_unposted(params)
        include_unassigned = ctx.include_unassigned(params)

        lines = project_scope.gl_lines(
            company, project, date_from, date_to, cost_center=cost_center,
            account_types=account_types, include_unposted=include_unposted)
        debit, credit, total = gl_totals(lines)

        account_rows = by_account(lines, natural='debit')
        for row in account_rows:
            row['share'] = pct(row['amount'], total)

        type_rows = by_account_type(lines)
        centre_rows = by_cost_center(lines, natural='debit')

        unassigned = ZERO
        if project is None and include_unassigned:
            unassigned_lines = project_scope.unassigned_gl_lines(
                company, date_from, date_to, include_unposted=include_unposted
            ).filter(account__account_type__in=account_types)
            _, _, unassigned = gl_totals(unassigned_lines)

        sections = [
            cards_section([
                card('Total Cost', fmt_number(total), color='danger', excel_sum='amount'),
                card('Accounts Used', fmt_int(len(account_rows)), color='primary', fmt=FMT_INT),
                card('Cost Centers', fmt_int(len(centre_rows)), color='info', fmt=FMT_INT),
                card('Largest Account', fmt_number(account_rows[0]['amount']) if account_rows else '0',
                     color='warning'),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'account_type': ', '.join(account_types),
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'voucher_basis': 'Posted and unposted' if include_unposted else 'Posted vouchers only',
                'untagged_spend': (fmt_number(unassigned) if project is None
                                   else 'Not applicable (project selected)'),
            }),
            breakdown_section(
                header='Cost by Account Type',
                rows=type_rows,
                columns=[
                    column('account_type', 'Account Type', width=1.8, excel_width=28),
                    column('amount', 'Amount', FMT_MONEY, width=1.3),
                ],
                chart=chart('donut', 'account_type', 'amount', title='Cost by Type'),
                share_column='amount',
                totals={'amount': 'sum'},
                empty_text='No cost booked for the selected filters.',
            ),
            breakdown_section(
                header='Cost by Cost Center',
                rows=top_n(centre_rows, 'amount', limit=12),
                columns=[
                    column('cost_center', 'Cost Center', width=1.8, excel_width=28),
                    column('kind', 'Kind', width=0.8, align='center', excel_width=12),
                    column('amount', 'Amount', FMT_MONEY, width=1.3),
                ],
                chart=chart('bar', 'cost_center', 'amount', title='Cost by Cost Center'),
                share_column='amount',
                totals={'amount': 'sum'},
                empty_text='No cost booked for the selected filters.',
            ),
            breakdown_section(
                header='Where the Money Concentrates',
                rows=self._pareto(account_rows, total),
                columns=[
                    column('account_name', 'Account', width=2.0, excel_width=32),
                    column('amount', 'Amount', FMT_MONEY, width=1.2),
                    column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0),
                ],
                chart=chart('pareto', 'account_name', 'amount', title='Top Cost Accounts'),
                empty_text='No cost booked for the selected filters.',
            ),
            table_section(
                header='Cost by Account — Detail',
                columns=DETAIL_COLUMNS,
                rows=account_rows,
                totals={'debit': 'sum', 'credit': 'sum', 'amount': 'sum'},
                empty_text='No cost booked for the selected filters.',
            ),
            note_section(
                'Every figure is the general ledger reached through the project\'s cost '
                'centers, on the account types listed above — the same source as the '
                'Project Cost Ledger, so the totals agree. Spend on a cost center with no '
                'project is reported in the parameters as untagged rather than folded in, '
                'because it belongs to no project and adding it here would break that '
                'agreement.',
                header='Basis',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _pareto(account_rows, total, limit=15):
        """Top accounts with a running cumulative share — the 'how few accounts
        make up most of the cost' view the chart draws."""
        rows, running = [], ZERO
        for row in account_rows[:limit]:
            running += dec(row['amount'])
            rows.append({
                'account_name': row['account_name'],
                'amount': row['amount'],
                'cumulative_pct': pct(running, total),
            })
        return rows
