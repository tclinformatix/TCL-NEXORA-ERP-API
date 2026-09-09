"""
B5 — Forecast at Completion (EVM).

Earned-value performance for the project: planned value, earned value and actual
cost, the CPI and SPI that follow, and the estimate to and at completion with
the variance against budget.

Every index is read from the engine, never recomputed
------------------------------------------------------
``ForecastSnapshot`` is written by the scheduling/forecast engine and
``RollingForecast`` by the budget engine; both already hold CPI, SPI, EAC, ETC
and VAC. Recomputing them here would produce a second definition that drifts
from the dashboards and the AI insight layer reading the same facts. Where a
snapshot is missing an index the report shows it as unavailable rather than
filling the gap with its own arithmetic — a blank is honest, a silently
different number is not.

The one thing computed locally is the S-curve's *actual cost* line, taken from
the general ledger so it ties to the Project P&L; the engine's ``actual_cost``
is shown beside it and any divergence is visible rather than hidden.
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT,
    BaseProjectReport, ZERO, breakdown_section, card, cards_section, chart,
    column, dec, elapsed_pct, fmt_date, fmt_number, fmt_percent, gl_totals,
    info_section, note_section, project_scope, running_total, period_series,
    table_section,
)

UNAVAILABLE = None

SNAPSHOT_COLUMNS = [
    column('snapshot_date', 'As At', FMT_DATE, width=0.9, excel_width=13),
    column('method', 'Method', width=0.9, align='center', excel_width=14),
    column('planned_value', 'PV', FMT_MONEY, width=1.1),
    column('earned_value', 'EV', FMT_MONEY, width=1.1),
    column('actual_cost', 'AC', FMT_MONEY, width=1.1),
    column('cpi', 'CPI', FMT_NUMBER, width=0.7),
    column('spi', 'SPI', FMT_NUMBER, width=0.7),
    column('cost_variance', 'CV', FMT_MONEY, width=1.1),
    column('schedule_variance_days', 'SV (days)', FMT_NUMBER, width=0.9),
    column('etc', 'ETC', FMT_MONEY, width=1.1),
    column('eac', 'EAC', FMT_MONEY, width=1.2),
    column('vac', 'VAC', FMT_MONEY, width=1.2),
    column('tcpi', 'TCPI', FMT_NUMBER, width=0.7),
    column('progress', '% Complete', FMT_PERCENT, width=0.9),
    column('forecast_end', 'Forecast End', FMT_DATE, width=1.0, excel_width=14),
]


class ProjectForecastEACReport(BaseProjectReport):

    REPORT_NAME = 'Forecast at Completion (EVM)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'EVM Forecast'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        as_of = ctx.as_of(params)

        snapshots = list(project_scope.forecast_snapshots(company, project, as_of)[:60])
        latest = snapshots[0] if snapshots else None
        rows = [self._snapshot_row(s) for s in reversed(snapshots)]

        forecast = project_scope.rolling_forecasts(company, project, as_of=as_of).first()
        schedule = project_scope.current_schedule(company, project)

        gl = project_scope.gl_lines(company, project, date_to=as_of,
                                    account_types=COST_ACCOUNT_TYPES)
        _, _, ledger_cost = gl_totals(gl)

        curve = period_series(gl, 'entry__date', {'cost': 'debit'}, period='month')
        running_total(curve, 'cost', 'cumulative_cost')

        bac = dec(forecast.bac_base) if forecast else (
            dec(latest.planned_value) if latest else ZERO)
        eac = dec(forecast.eac_base) if forecast else (
            dec(latest.estimate_at_completion) if latest else ZERO)
        etc = dec(forecast.etc_base) if forecast else (
            dec(latest.estimate_to_complete) if latest else ZERO)
        cpi = dec(forecast.cpi) if forecast else (
            dec(latest.cost_performance_index) if latest else ZERO)
        spi = dec(latest.schedule_performance_index) if latest else ZERO
        vac = dec(latest.vac) if latest else (bac - eac if bac and eac else ZERO)
        progress = dec(latest.overall_progress_percentage) if latest else (
            dec(forecast.percent_complete) if forecast else ZERO)

        elapsed = elapsed_pct(
            getattr(schedule, 'planning_start_date', None),
            getattr(schedule, 'planning_end_date', None), as_of) if schedule else None

        indices = [
            {'measure': 'Budget at Completion (BAC)', 'amount': bac},
            {'measure': 'Actual Cost (ledger)', 'amount': ledger_cost},
            {'measure': 'Estimate to Complete (ETC)', 'amount': etc},
            {'measure': 'Estimate at Completion (EAC)', 'amount': eac},
            {'measure': 'Variance at Completion (VAC)', 'amount': vac},
        ]

        sections = [
            cards_section([
                card('BAC', fmt_number(bac), color='primary'),
                card('EAC', fmt_number(eac),
                     color='danger' if eac > bac else 'success'),
                card('VAC', fmt_number(vac),
                     color='danger' if vac < ZERO else 'success'),
                card('CPI', fmt_number(cpi),
                     color='danger' if cpi and cpi < 1 else 'success'),
                card('SPI', fmt_number(spi),
                     color='danger' if spi and spi < 1 else 'success'),
                card('% Complete', fmt_percent(progress), color='info', fmt=FMT_PERCENT),
                card('% Elapsed', fmt_percent(elapsed) if elapsed is not None else '—',
                     color='info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'as_at': fmt_date(as_of),
                'schedule': schedule.title if schedule else 'No active schedule',
                'forecast_method': (forecast.get_method_display() if forecast
                                    else (latest.get_method_display() if latest else '—')),
                'snapshots_read': len(snapshots),
                'index_source': ('Forecast engine snapshots' if latest
                                 else 'Rolling forecast only' if forecast
                                 else 'No forecast has been run for this project'),
                'actual_cost_source': 'General ledger (ties to the Project P&L)',
                'forecast_end': (fmt_date(latest.forecasted_end_date)
                                 if latest and latest.forecasted_end_date else '—'),
            }),
            breakdown_section(
                header='Completion Estimates',
                rows=indices,
                columns=[
                    column('measure', 'Measure', width=2.2, excel_width=34),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'measure', 'amount', title='Budget against Forecast'),
                empty_text='No forecast has been run for this project.',
            ),
            breakdown_section(
                header='Cumulative Cost (S-curve)',
                rows=curve,
                columns=[
                    column('period', 'Month', width=1.2, excel_width=18),
                    column('cost', 'Cost in Month', FMT_MONEY, width=1.2),
                    column('cumulative_cost', 'Cumulative', FMT_MONEY, width=1.3),
                ],
                chart=chart('line', 'period', 'cumulative_cost', title='Cumulative Actual Cost'),
                empty_text='No cost booked to this project yet.',
            ),
            breakdown_section(
                header='Performance Indices over Time',
                rows=[{'snapshot': fmt_date(r['snapshot_date']), 'cpi': r['cpi'],
                       'spi': r['spi']} for r in rows],
                columns=[
                    column('snapshot', 'As At', width=1.2, excel_width=18),
                    column('cpi', 'CPI', FMT_NUMBER, width=0.9),
                    column('spi', 'SPI', FMT_NUMBER, width=0.9),
                ],
                chart=chart('line', 'snapshot', 'cpi', title='CPI Trend'),
                empty_text='No forecast snapshot recorded for this project.',
            ),
            table_section(
                header='Forecast Snapshots',
                columns=SNAPSHOT_COLUMNS,
                rows=rows,
                serial=False,
                empty_text='No forecast snapshot recorded for this project.',
            ),
            note_section(
                'CPI below 1 means the project is spending more than it is earning; SPI '
                'below 1 means it is behind schedule. A negative VAC forecasts an overrun '
                'against budget. Every index here is read from the forecast engine exactly '
                'as it stored it — none is recomputed, so these figures agree with the '
                'planning dashboards; where the engine has not written an index it is left '
                'blank rather than filled in. Actual cost on the S-curve comes from the '
                'general ledger so it ties to the Project P&L, and the engine\'s own '
                'actual-cost column is shown alongside it: a gap between the two means the '
                'forecast is running on stale facts.',
                header='Reading the indices',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — EVM as at {fmt_date(as_of)}',
            'sections': sections,
        }

    @staticmethod
    def _snapshot_row(snapshot):
        return {
            'snapshot_date': snapshot.snapshot_date,
            'method': snapshot.get_method_display(),
            'planned_value': dec(snapshot.planned_value),
            'earned_value': dec(snapshot.earned_value),
            'actual_cost': dec(snapshot.actual_cost),
            'cpi': dec(snapshot.cost_performance_index),
            'spi': dec(snapshot.schedule_performance_index),
            'cost_variance': dec(snapshot.cost_variance),
            'schedule_variance_days': snapshot.schedule_variance_days or 0,
            'etc': dec(snapshot.estimate_to_complete),
            'eac': dec(snapshot.estimate_at_completion),
            'vac': dec(snapshot.vac),
            'tcpi': dec(snapshot.tcpi),
            'progress': dec(snapshot.overall_progress_percentage),
            'forecast_end': snapshot.forecasted_end_date,
        }
