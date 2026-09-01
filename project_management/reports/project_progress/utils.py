"""
D2 — Physical & Financial Progress.

Physical progress — what has actually been built, from site measurement and
daily progress reports — set against financial progress on a cost-to-cost basis,
with milestone status and schedule variance.

The two rarely agree, and the gap is the finding
------------------------------------------------
Financial progress ahead of physical means money is going out faster than work
is coming in — the classic early warning on a construction project. Physical
ahead of financial usually means unbilled work or uncosted materials. The report
puts both on one S-curve so the divergence is visible rather than inferred.

Physical progress is taken from measured value against contract value where work
measurements exist, and falls back to the schedule's weighted task progress
otherwise. Which basis was used is always stated — the two are not interchangeable
and a reader needs to know which one they are looking at.
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT,
    BaseProjectReport, ZERO, breakdown_section, card, cards_section, chart,
    column, dec, elapsed_pct, fmt_date, fmt_int, fmt_number, fmt_percent,
    gl_totals, info_section, merge_series, note_section, pct, period_series,
    project_scope, running_total, table_section,
)
from ..catalogue.registry import window_days

MEASURED, SCHEDULE, NONE = 'measured', 'schedule', 'none'

MEASUREMENT_COLUMNS = [
    column('measurement_no', 'Measurement', width=1.1, excel_width=18),
    column('period', 'Period', width=1.4, excel_width=22),
    column('boq_item', 'BOQ Item', width=2.0, excel_width=32),
    column('previous_cum_qty', 'Previous Cum.', FMT_NUMBER, width=1.1),
    column('current_qty', 'This Period', FMT_NUMBER, width=1.0),
    column('cumulative_qty', 'Cumulative', FMT_NUMBER, width=1.0),
    column('rate_snapshot', 'Rate', FMT_MONEY, width=1.0),
    column('measured_value', 'Measured Value', FMT_MONEY, width=1.2),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
]

MILESTONE_COLUMNS = [
    column('name', 'Milestone', width=2.2, excel_width=34),
    column('milestone_type', 'Type', width=1.0, align='center', excel_width=16),
    column('target_date', 'Target', FMT_DATE, width=0.9, excel_width=13),
    column('actual_date', 'Actual', FMT_DATE, width=0.9, excel_width=13),
    column('slippage_days', 'Slippage (days)', FMT_INT, width=1.0),
    column('status', 'Status', width=1.0, align='center', excel_width=16),
]


class ProjectProgressReport(BaseProjectReport):

    REPORT_NAME = 'Physical & Financial Progress'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Progress'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-progress'))
        work, work_ids = ctx.resolve_project_work(params, company, project)
        work_type = ctx.resolve_work_type(params, company, project)
        wbs, wbs_ids = ctx.resolve_work_breakdown(params, company, project)

        measurements = project_scope.work_measurements(
            company, project, date_from, date_to)
        if wbs_ids:
            measurements = measurements.filter(boq_line__work_breakdown_id__in=wbs_ids)
        if work_ids:
            measurements = measurements.filter(
                boq_line__boq_header__project_work_id__in=work_ids)
        measurements = measurements.order_by('period_to', 'measurement_no')

        measurement_rows, measured_value = self._measurement_rows(measurements)

        contracts = project_scope.contracts(company, project)
        contract_value = sum((dec(c.contract_value) for c in contracts), ZERO)

        gl = project_scope.gl_lines(company, project, date_to=date_to,
                                    account_types=COST_ACCOUNT_TYPES)
        _, _, cost_to_date = gl_totals(gl)

        run = project_scope.revenue_runs(company, project, as_of=date_to).first()
        estimated_cost = dec(run.estimated_cost_snapshot) if run else ZERO
        financial_pct = (pct(cost_to_date, estimated_cost) if estimated_cost
                         else pct(cost_to_date, contract_value))

        physical_pct, basis = self._physical_progress(
            company, project, measured_value, contract_value, run)

        schedule = project_scope.current_schedule(company, project)
        elapsed = elapsed_pct(
            getattr(schedule, 'planning_start_date', None),
            getattr(schedule, 'planning_end_date', None), date_to) if schedule else None

        milestone_rows, milestone_summary = self._milestone_rows(company, project)
        dprs = project_scope.daily_progress_reports(company, project, date_from, date_to)

        curve = self._s_curve(measurements, gl, contract_value, estimated_cost or contract_value)

        sections = [
            cards_section([
                card('Physical Progress', fmt_percent(physical_pct),
                     color='info', fmt=FMT_PERCENT),
                card('Financial Progress', fmt_percent(financial_pct),
                     color='warning', fmt=FMT_PERCENT),
                card('Divergence', fmt_percent(physical_pct - financial_pct),
                     color='danger' if physical_pct < financial_pct else 'success',
                     fmt=FMT_PERCENT),
                card('Time Elapsed',
                     fmt_percent(elapsed) if elapsed is not None else '—',
                     color='info', fmt=FMT_PERCENT),
                card('Measured Value', fmt_number(measured_value),
                     color='primary', excel_sum='measured_value'),
                card('Cost to Date', fmt_number(cost_to_date), color='warning'),
                card('Milestones Achieved',
                     fmt_int(milestone_summary['achieved']), color='success', fmt=FMT_INT),
                card('Milestones Missed',
                     fmt_int(milestone_summary['missed']),
                     color='danger' if milestone_summary['missed'] else 'success',
                     fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'project_work': work.project_work_name if work else 'All divisions',
                'work_type': work_type.work_type if work_type else 'All work types',
                'work_breakdown': wbs.name if wbs else 'All work breakdowns',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'physical_basis': {
                    MEASURED: 'Measured value against contract value',
                    SCHEDULE: 'Weighted task progress from the project schedule',
                    NONE: 'No measurement or schedule progress recorded',
                }[basis],
                'financial_basis': ('Cost to date against estimated cost at completion'
                                    if estimated_cost
                                    else 'Cost to date against contract value'),
                'daily_progress_reports': fmt_int(dprs.count()),
                'schedule': schedule.title if schedule else 'No active schedule',
            }),
            breakdown_section(
                header='Progress against Time',
                rows=[
                    {'measure': 'Physical', 'percent': physical_pct},
                    {'measure': 'Financial', 'percent': financial_pct},
                    {'measure': 'Time elapsed', 'percent': elapsed or ZERO},
                ],
                columns=[
                    column('measure', 'Measure', width=1.6, excel_width=26),
                    column('percent', 'Percent', FMT_PERCENT, width=1.3),
                ],
                chart=chart('bar', 'measure', 'percent', title='Progress vs Time'),
            ),
            breakdown_section(
                header='S-curve — Cumulative Physical against Financial',
                rows=curve,
                columns=[
                    column('period', 'Month', width=1.2, excel_width=18),
                    column('physical_pct', 'Physical %', FMT_PERCENT, width=1.1),
                    column('financial_pct', 'Financial %', FMT_PERCENT, width=1.1),
                ],
                chart=chart('line', 'period', 'financial_pct', title='S-curve'),
                empty_text='Not enough measurement or cost history to draw a curve.',
            ),
            breakdown_section(
                header='Milestone Status',
                rows=[{'status': key.title(), 'count': value}
                      for key, value in milestone_summary.items() if key != 'total'],
                columns=[
                    column('status', 'Status', width=1.4, excel_width=22),
                    column('count', 'Milestones', FMT_INT, width=1.0),
                ],
                chart=chart('donut', 'status', 'count', title='Milestones'),
                empty_text='No milestone defined for this project.',
            ),
            table_section(
                header='Work Measurements',
                columns=MEASUREMENT_COLUMNS,
                rows=measurement_rows,
                totals={'current_qty': 'sum', 'measured_value': 'sum'},
                empty_text='No work measurement recorded for the selected filters.',
            ),
            table_section(
                header='Milestones',
                columns=MILESTONE_COLUMNS,
                rows=milestone_rows,
                empty_text='No milestone defined for this project.',
            ),
            note_section(
                'Physical progress ahead of financial usually means work done but not yet '
                'billed or costed; financial ahead of physical means money is leaving '
                'faster than work is arriving, which is the early warning worth acting on. '
                'The basis used for physical progress is stated in the parameters above '
                'and is not interchangeable between runs — measured value and weighted '
                'task progress answer slightly different questions, and a project can '
                'switch between them as site measurement starts.',
                header='Reading the divergence',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — progress to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _measurement_rows(measurements):
        rows, total = [], ZERO
        for record in measurements:
            value = dec(record.measured_value)
            total += value
            rows.append({
                'measurement_no': record.measurement_no,
                'period': f'{fmt_date(record.period_from)} – {fmt_date(record.period_to)}',
                'boq_item': (record.boq_line.item_name or record.boq_line.description
                             if record.boq_line_id else '—'),
                'previous_cum_qty': dec(record.previous_cum_qty),
                'current_qty': dec(record.current_qty),
                'cumulative_qty': dec(record.cumulative_qty),
                'rate_snapshot': dec(record.rate_snapshot),
                'measured_value': value,
                'status': record.get_status_display(),
            })
        return rows, total

    @staticmethod
    def _physical_progress(company, project, measured_value, contract_value, run):
        """Measured value first, schedule progress second — and always say which."""
        if measured_value and contract_value:
            return pct(measured_value, contract_value), MEASURED
        if run and dec(run.percent_complete):
            return dec(run.percent_complete), MEASURED
        schedule = project_scope.current_schedule(company, project)
        if schedule:
            snapshot = project_scope.forecast_snapshots(company, project).first()
            if snapshot and dec(snapshot.overall_progress_percentage):
                return dec(snapshot.overall_progress_percentage), SCHEDULE
        return ZERO, NONE

    @staticmethod
    def _milestone_rows(company, project):
        rows = []
        summary = {'total': 0, 'achieved': 0, 'missed': 0, 'upcoming': 0,
                   'at_risk': 0, 'deferred': 0}
        for milestone in project_scope.milestones(company, project).order_by('target_date'):
            slippage = None
            if milestone.actual_date and milestone.target_date:
                slippage = (milestone.actual_date - milestone.target_date).days
            rows.append({
                'name': milestone.name,
                'milestone_type': milestone.get_milestone_type_display(),
                'target_date': milestone.target_date,
                'actual_date': milestone.actual_date,
                'slippage_days': slippage if slippage is not None else 0,
                'status': milestone.get_status_display(),
            })
            summary['total'] += 1
            if milestone.status in summary:
                summary[milestone.status] += 1
        return rows, summary

    @staticmethod
    def _s_curve(measurements, gl, contract_value, cost_basis):
        """Cumulative physical and financial percentage on the same monthly
        buckets, merged on date so the two lines are comparable point by point."""
        physical = period_series(measurements, 'period_to',
                                 {'measured': 'measured_value'}, period='month')
        running_total(physical, 'measured', 'cumulative_measured')

        financial = period_series(gl, 'entry__date', {'cost': 'debit'}, period='month')
        running_total(financial, 'cost', 'cumulative_cost')

        rows = merge_series((physical, ('cumulative_measured',)),
                            (financial, ('cumulative_cost',)))
        # merge_series zero-fills gaps; carry the last cumulative forward instead,
        # or a month with no activity would read as a drop back to zero.
        last_physical = last_financial = ZERO
        for row in rows:
            last_physical = row['cumulative_measured'] or last_physical
            last_financial = row['cumulative_cost'] or last_financial
            row['physical_pct'] = pct(last_physical, contract_value)
            row['financial_pct'] = pct(last_financial, cost_basis)
        return rows
