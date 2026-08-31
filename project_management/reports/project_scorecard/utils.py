"""
D3 — Project Scorecard. The executive one-pager.

One page, one project, twelve numbers and four charts: contract and revised
value, certified and recognised, cost and margin, percent complete, CPI and SPI,
open commitments, WIP and retention — plus the risks still open and the
milestones coming up.

Portrait, deliberately: this is the page that gets printed and taken into a
meeting, and a landscape sheet of KPI cards reads worse on paper than it does on
screen.

Every figure is read from a fact that already exists — ``financial_snapshot`` for
the money (the same function the Portfolio Profitability Ranking uses, so a
project's margin is identical in both), ``ForecastSnapshot`` for the indices,
``BudgetVariance`` for the variance. Nothing is recomputed here; a scorecard that
disagreed with the detailed report behind it would be worse than no scorecard.
"""

from datetime import timedelta

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport,
    ZERO, breakdown_section, card, cards_section, chart, column, dec,
    elapsed_pct, fmt_date, fmt_int, fmt_number, fmt_percent, info_section,
    note_section, pct, project_scope, table_section,
)

UPCOMING_DAYS = 90

RISK_COLUMNS = [
    column('title', 'Risk', width=2.4, excel_width=38),
    column('category', 'Category', width=1.2, excel_width=20),
    column('severity', 'Severity', width=0.9, align='center', excel_width=14),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('owner', 'Owner', width=1.3, excel_width=22),
]

MILESTONE_COLUMNS = [
    column('name', 'Milestone', width=2.4, excel_width=38),
    column('target_date', 'Target', FMT_DATE, width=1.0, excel_width=14),
    column('days_away', 'Days Away', FMT_INT, width=0.9),
    column('status', 'Status', width=1.0, align='center', excel_width=16),
]


class ProjectScorecardReport(BaseProjectReport):

    REPORT_NAME = 'Project Scorecard'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Scorecard'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        as_of = ctx.as_of(params)

        snapshot = project_scope.financial_snapshot(company, project, date_to=as_of)

        forecast_snapshot = project_scope.forecast_snapshots(
            company, project, as_of).first()
        cpi = (dec(forecast_snapshot.cost_performance_index)
               if forecast_snapshot else snapshot['cpi'])
        spi = (dec(forecast_snapshot.schedule_performance_index)
               if forecast_snapshot else ZERO)

        schedule = project_scope.current_schedule(company, project)
        elapsed = elapsed_pct(
            getattr(schedule, 'planning_start_date', None),
            getattr(schedule, 'planning_end_date', None), as_of) if schedule else None

        contract = project_scope.contracts(company, project).first()
        risk_rows = self._risk_rows(company, project)
        milestone_rows = self._upcoming_milestones(company, project, as_of)

        money = [
            {'measure': 'Revised contract value', 'amount': snapshot['revised_value']},
            {'measure': 'Certified to date', 'amount': snapshot['certified']},
            {'measure': 'Revenue recognised', 'amount': snapshot['recognised']},
            {'measure': 'Cost incurred', 'amount': snapshot['cost']},
            {'measure': 'Margin', 'amount': snapshot['margin']},
        ]
        exposure = [
            {'measure': 'Open commitments', 'amount': snapshot['committed']},
            {'measure': 'WIP balance', 'amount': snapshot['wip_balance']},
            {'measure': 'Retention held', 'amount': snapshot['retention_held']},
            {'measure': 'Unbilled revenue', 'amount': snapshot['unbilled']},
        ]

        sections = [
            cards_section([
                card('Contract Value', fmt_number(snapshot['contract_value']),
                     color='primary'),
                card('Revised Value', fmt_number(snapshot['revised_value']),
                     color='primary'),
                card('Certified', fmt_number(snapshot['certified']), color='info'),
                card('Revenue Recognised', fmt_number(snapshot['recognised']),
                     color='info'),
                card('Cost', fmt_number(snapshot['cost']), color='warning'),
                card('Margin', fmt_number(snapshot['margin']),
                     color='success' if snapshot['margin'] >= ZERO else 'danger'),
                card('Margin %', fmt_percent(snapshot['margin_pct']),
                     color='success' if snapshot['margin_pct'] >= ZERO else 'danger',
                     fmt=FMT_PERCENT),
                card('% Complete', fmt_percent(snapshot['percent_complete']),
                     color='info', fmt=FMT_PERCENT),
                card('CPI', fmt_number(cpi),
                     color='danger' if cpi and cpi < 1 else 'success'),
                card('SPI', fmt_number(spi),
                     color='danger' if spi and spi < 1 else 'success'),
                card('Open Commitments', fmt_number(snapshot['committed']),
                     color='warning'),
                card('WIP Balance', fmt_number(snapshot['wip_balance']), color='info'),
                card('Retention Held', fmt_number(snapshot['retention_held']),
                     color='primary'),
                card('Forecast Margin', fmt_number(snapshot['forecast_margin']),
                     color='success' if snapshot['forecast_margin'] >= ZERO else 'danger'),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'project_type': (project.project_type.type_name
                                 if project.project_type_id else '—'),
                'location': (project.project_location.location_name
                             if project.project_location_id else '—'),
                'manager': (project.manager.employee_full_name
                            if project.manager_id else '—'),
                'client': contract.client_name if contract else '—',
                'contract': contract.contract_no if contract else 'No contract',
                'as_at': fmt_date(as_of),
                'revenue_basis': ('Percentage of completion'
                                  if snapshot['revenue_basis'] == 'poc'
                                  else 'Certified value (no posted revenue run)'),
                'time_elapsed': fmt_percent(elapsed) if elapsed is not None else '—',
                'open_risks': fmt_int(len(risk_rows)),
            }),
            breakdown_section(
                header='Value, Revenue and Cost',
                rows=money,
                columns=[
                    column('measure', 'Measure', width=2.2, excel_width=34),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'measure', 'amount', title='Financial Position'),
            ),
            breakdown_section(
                header='Outstanding Exposure',
                rows=exposure,
                columns=[
                    column('measure', 'Measure', width=2.2, excel_width=34),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('donut', 'measure', 'amount', title='Exposure Mix'),
                share_column='amount',
                totals={'amount': 'sum'},
            ),
            breakdown_section(
                header='Progress against Time and Budget',
                rows=[
                    {'measure': 'Work complete', 'percent': snapshot['percent_complete']},
                    {'measure': 'Time elapsed', 'percent': elapsed or ZERO},
                    {'measure': 'Budget consumed',
                     'percent': pct(snapshot['cost'], snapshot['revised_value'])},
                    {'measure': 'Value certified',
                     'percent': pct(snapshot['certified'], snapshot['revised_value'])},
                ],
                columns=[
                    column('measure', 'Measure', width=2.0, excel_width=32),
                    column('percent', 'Percent', FMT_PERCENT, width=1.3),
                ],
                chart=chart('bar', 'measure', 'percent', title='Progress'),
            ),
            table_section(
                header=f'Milestones due in the next {UPCOMING_DAYS} days',
                columns=MILESTONE_COLUMNS,
                rows=milestone_rows,
                serial=False,
                empty_text=f'No milestone falls due in the next {UPCOMING_DAYS} days.',
            ),
            table_section(
                header='Open Risks',
                columns=RISK_COLUMNS,
                rows=risk_rows,
                serial=False,
                empty_text='No open risk recorded for this project.',
            ),
            note_section(
                'Every figure on this page is read from the same facts the detailed '
                'reports use — the money from the shared project financial snapshot, the '
                'indices from the forecast engine — so this scorecard cannot disagree with '
                'the Project P&L, the Portfolio Profitability Ranking or the EVM forecast '
                'behind it. Where a project has no posted revenue-recognition run, revenue '
                'falls back to certified value and the parameters say so. Open commitments '
                'and WIP are exposure, not cost: neither is in the margin above.',
                header='Where these numbers come from',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — as at {fmt_date(as_of)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _risk_rows(company, project):
        rows = []
        risks = project_scope.risks(company, project).exclude(
            status__in=('closed', 'realised', 'retired'))
        for risk in risks.order_by('-created_at')[:15]:
            rows.append({
                'title': getattr(risk, 'title', None) or getattr(risk, 'name', '—'),
                'category': risk.category.name if risk.category_id else '—',
                'severity': (risk.get_severity_display()
                             if hasattr(risk, 'get_severity_display') else '—'),
                'status': (risk.get_status_display()
                           if hasattr(risk, 'get_status_display') else risk.status),
                'owner': (risk.owner.employee_full_name
                          if getattr(risk, 'owner_id', None) else '—'),
            })
        return rows

    @staticmethod
    def _upcoming_milestones(company, project, as_of):
        horizon = as_of + timedelta(days=UPCOMING_DAYS)
        milestones = project_scope.milestones(company, project).filter(
            target_date__gte=as_of, target_date__lte=horizon,
        ).exclude(status='achieved').order_by('target_date')
        return [{
            'name': milestone.name,
            'target_date': milestone.target_date,
            'days_away': (milestone.target_date - as_of).days,
            'status': milestone.get_status_display(),
        } for milestone in milestones]
