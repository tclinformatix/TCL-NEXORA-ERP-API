"""
A9 — Portfolio Profitability Ranking.

Every project the user can see, side by side, ranked by margin percentage
**worst first** — the ordering is the report's point. A ranking that opened with
the best performers would bury the projects that need a decision, which is the
only reason anyone opens a portfolio view.

Each row comes from ``project_scope.financial_snapshot``, the same function the
Project Scorecard uses, so a project's margin here and on its own scorecard can
never disagree.

Cost of the query
-----------------
This is the one report that runs a per-project aggregate rather than one grouped
query — the snapshot spans six unrelated modules and cannot be expressed as a
single join. It is bounded by the number of projects in a company, and each
snapshot is a handful of indexed aggregates. Projects with no financial activity
at all are dropped unless ``include_zero`` is set, which keeps the common case
small.
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, fmt_percent,
    info_section, note_section, pct, project_scope, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('project_code', 'Code', width=0.9, excel_width=16),
    column('project_name', 'Project', width=2.0, excel_width=32),
    column('manager', 'Manager', width=1.3, excel_width=22),
    column('revised_value', 'Revised Value', FMT_MONEY, width=1.2),
    column('certified', 'Certified', FMT_MONEY, width=1.2),
    column('revenue', 'Revenue', FMT_MONEY, width=1.2),
    column('cost', 'Cost', FMT_MONEY, width=1.2),
    column('margin', 'Margin', FMT_MONEY, width=1.2, formula='={revenue}-{cost}'),
    column('margin_pct', 'Margin %', FMT_PERCENT, width=0.9,
           formula='=IF({revenue}=0,0,{margin}/{revenue}*100)'),
    column('percent_complete', '% Complete', FMT_PERCENT, width=0.9),
    column('committed', 'Committed', FMT_MONEY, width=1.2),
    column('wip_balance', 'WIP', FMT_MONEY, width=1.1),
    column('eac', 'EAC', FMT_MONEY, width=1.2),
    column('forecast_margin', 'Forecast Margin', FMT_MONEY, width=1.2),
]


class ProjectProfitabilityRankingReport(BaseProjectReport):

    REPORT_NAME = 'Portfolio Profitability Ranking'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Profitability Ranking'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-profitability-ranking'))
        manager = ctx.resolve_employee(params, company, key='manager')
        include_zero = ctx.include_zero(params)
        search = ctx.search(params)

        projects = ctx.company_projects(company).select_related(
            'project_type', 'manager', 'project_location')
        if manager is not None:
            projects = projects.filter(manager=manager)
        if search:
            projects = self._search(projects, search)
        projects = projects.order_by('project_name')

        rows = []
        for project in projects:
            snapshot = project_scope.financial_snapshot(company, project, date_from, date_to)
            if not include_zero and self._is_dormant(snapshot):
                continue
            rows.append({
                **{key: snapshot[key] for key in (
                    'project_code', 'project_name', 'revised_value', 'certified',
                    'revenue', 'cost', 'margin', 'margin_pct', 'percent_complete',
                    'committed', 'wip_balance', 'eac', 'forecast_margin')},
                'manager': (project.manager.employee_full_name
                            if project.manager_id else '—'),
            })

        # Worst margin first — see the module docstring.
        rows.sort(key=lambda r: (r['margin_pct'], r['margin']))

        totals = {key: sum((r[key] for r in rows), ZERO) for key in
                  ('revised_value', 'certified', 'revenue', 'cost', 'margin',
                   'committed', 'wip_balance')}
        portfolio_margin_pct = pct(totals['margin'], totals['revenue'])
        loss_making = [r for r in rows if r['margin'] < ZERO]

        sections = [
            cards_section([
                card('Projects', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Portfolio Revenue', fmt_number(totals['revenue']),
                     color='info', excel_sum='revenue'),
                card('Portfolio Cost', fmt_number(totals['cost']),
                     color='warning', excel_sum='cost'),
                card('Portfolio Margin', fmt_number(totals['margin']),
                     color='success' if totals['margin'] >= ZERO else 'danger'),
                card('Portfolio Margin %', fmt_percent(portfolio_margin_pct),
                     color='success' if portfolio_margin_pct >= ZERO else 'danger',
                     fmt=FMT_PERCENT),
                card('Loss-making Projects', fmt_int(len(loss_making)),
                     color='danger' if loss_making else 'success', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'manager': manager.employee_full_name if manager else 'All managers',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'dormant_projects': 'Included' if include_zero else 'Excluded',
                'ordering': 'Lowest margin % first',
                'search': search or '—',
            }),
            breakdown_section(
                header='Margin by Project',
                rows=top_n(
                    [{'project_name': r['project_name'], 'margin': r['margin']}
                     for r in rows], 'margin', limit=15),
                columns=[
                    column('project_name', 'Project', width=2.0, excel_width=32),
                    column('margin', 'Margin', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'project_name', 'margin', title='Margin by Project'),
                empty_text='No project with financial activity in this period.',
            ),
            breakdown_section(
                header='Revenue against Cost by Project',
                rows=[{'project_name': r['project_name'], 'revenue': r['revenue'],
                       'cost': r['cost']} for r in rows[:15]],
                columns=[
                    column('project_name', 'Project', width=2.0, excel_width=32),
                    column('revenue', 'Revenue', FMT_MONEY, width=1.2),
                    column('cost', 'Cost', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'project_name', None,
                            title='Revenue vs Cost',
                            series=[('revenue', 'Revenue'), ('cost', 'Cost')]),
                empty_text='No project with financial activity in this period.',
            ),
            table_section(
                header='Projects Ranked by Margin',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('revised_value', 'certified', 'revenue', 'cost', 'margin',
                         'committed', 'wip_balance', 'eac', 'forecast_margin')},
                empty_text='No project with financial activity for the selected filters.',
            ),
            note_section(
                'Every project row is built by the same function the individual Project '
                'Scorecard uses, so the two always agree. Revenue is percentage-of-'
                'completion where a posted revenue-recognition run exists and certified '
                'value otherwise, and cost is always the general ledger — WIP balance is '
                'shown for context but never added to cost, because capitalised cost is '
                'already in the ledger and adding it would count it twice. Projects with '
                'no contract, no certification and no cost are treated as dormant and '
                'omitted unless you ask for them.',
                header='Basis and comparability',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'Portfolio — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _search(projects, search):
        from django.db.models import Q
        return projects.filter(
            Q(project_name__icontains=search) | Q(project_code__icontains=search)
            | Q(short_name__icontains=search))

    @staticmethod
    def _is_dormant(snapshot):
        """No contract, nothing certified and nothing spent — a project that has
        been created but not started. Ranking it at 0% margin alongside real
        projects would be noise."""
        return all(snapshot[key] == ZERO for key in
                   ('contract_value', 'certified', 'cost', 'committed'))
