"""
C5 — Equipment & Asset Utilisation.

Assets deployed to the project: hours run against idle and breakdown, fuel and
hire cost, and the maintenance work orders raised against them with their labour,
parts and external cost.

Two sources, kept in separate bands because they are different facts
--------------------------------------------------------------------
``AssetWorkLog`` (asset management) records what a *company asset* did on the
project — meter readings and run hours, with the asset itself owned centrally.
``EquipmentLog`` (site execution) records what a *planning resource* did, with
fuel and hire cost attached. A hired excavator appears in the second and not the
first; an owned one usually appears in both, for different periods. Summing them
into one utilisation figure would double-count the overlap, so they are reported
side by side and the total is per band.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProjectReport,
    ZERO, breakdown_section, card, cards_section, chart, column, dec, fmt_date,
    fmt_int, fmt_number, info_section, note_section, pct,
    project_scope, table_section, top_n,
)
from ..catalogue.registry import window_days

WORK_LOG_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('asset', 'Asset', width=2.0, excel_width=32),
    column('operator', 'Operator', width=1.4, excel_width=22),
    column('start_meter', 'Start Meter', FMT_NUMBER, width=1.0),
    column('end_meter', 'End Meter', FMT_NUMBER, width=1.0),
    column('run_hours', 'Run Hours', FMT_NUMBER, width=1.0),
    column('cost_center', 'Cost Center', width=1.3, excel_width=22),
]

EQUIPMENT_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('resource', 'Equipment', width=1.9, excel_width=30),
    column('working_hours', 'Working', FMT_NUMBER, width=0.9),
    column('idle_hours', 'Idle', FMT_NUMBER, width=0.9),
    column('breakdown_hours', 'Breakdown', FMT_NUMBER, width=0.9),
    column('availability_pct', 'Availability', FMT_PERCENT, width=1.0),
    column('fuel_qty', 'Fuel Qty', FMT_NUMBER, width=0.9),
    column('fuel_cost', 'Fuel Cost', FMT_MONEY, width=1.1),
    column('hire_cost', 'Hire Cost', FMT_MONEY, width=1.1),
    column('total_cost', 'Total Cost', FMT_MONEY, width=1.2,
           formula='={fuel_cost}+{hire_cost}'),
]

WORK_ORDER_COLUMNS = [
    column('wo_number', 'WO No', width=1.1, excel_width=18),
    column('scheduled_date', 'Scheduled', FMT_DATE, width=0.9, excel_width=13),
    column('asset', 'Asset', width=1.8, excel_width=30),
    column('maintenance_type', 'Type', width=1.0, align='center', excel_width=16),
    column('status', 'Status', width=1.0, align='center', excel_width=16),
    column('downtime_hours', 'Downtime', FMT_NUMBER, width=0.9),
    column('labor_cost', 'Labour', FMT_MONEY, width=1.1),
    column('parts_cost', 'Parts', FMT_MONEY, width=1.1),
    column('external_cost', 'External', FMT_MONEY, width=1.1),
    column('total_cost', 'Total', FMT_MONEY, width=1.2,
           formula='={labor_cost}+{parts_cost}+{external_cost}'),
]


class ProjectEquipmentAssetReport(BaseProjectReport):

    REPORT_NAME = 'Equipment & Asset Utilisation'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Equipment & Assets'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-equipment-asset'))
        cost_center = ctx.resolve_cost_center(params, company, project)
        search = ctx.search(params)

        work_logs = project_scope.asset_work_logs(company, project, date_from, date_to)
        if cost_center is not None:
            work_logs = work_logs.filter(cost_center=cost_center)
        if search:
            work_logs = work_logs.filter(asset__name__icontains=search)
        work_log_rows, run_hours = self._work_log_rows(work_logs.order_by('work_date'))

        equipment = project_scope.equipment_logs(company, project, date_from, date_to)
        if search:
            equipment = equipment.filter(resource__name__icontains=search)
        equipment_rows, equipment_totals = self._equipment_rows(
            equipment.order_by('log_date'))

        work_orders = project_scope.asset_work_orders(company, project, date_from, date_to)
        if cost_center is not None:
            work_orders = work_orders.filter(cost_center=cost_center)
        work_order_rows, maintenance_cost = self._work_order_rows(
            work_orders.order_by('scheduled_date'))

        assignments = project_scope.asset_assignments(company, project)
        by_asset = self._group(work_log_rows, 'asset', 'run_hours')

        total_equipment_cost = (equipment_totals['fuel_cost']
                                + equipment_totals['hire_cost'])
        hours_total = (equipment_totals['working_hours']
                       + equipment_totals['idle_hours']
                       + equipment_totals['breakdown_hours'])

        sections = [
            cards_section([
                card('Assets Assigned', fmt_int(assignments.count()),
                     color='primary', fmt=FMT_INT),
                card('Run Hours (assets)', fmt_number(run_hours),
                     color='info', excel_sum='run_hours'),
                card('Working Hours (equipment)',
                     fmt_number(equipment_totals['working_hours']), color='info'),
                card('Availability',
                     fmt_number(pct(equipment_totals['working_hours'], hours_total)),
                     color='success', fmt=FMT_PERCENT),
                card('Fuel & Hire Cost', fmt_number(total_equipment_cost), color='warning'),
                card('Maintenance Cost', fmt_number(maintenance_cost), color='danger'),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'asset_work_logs': fmt_int(len(work_log_rows)),
                'equipment_logs': fmt_int(len(equipment_rows)),
                'maintenance_orders': fmt_int(len(work_order_rows)),
                'search': search or '—',
            }),
            breakdown_section(
                header='Run Hours by Asset',
                rows=top_n(by_asset, 'run_hours', limit=12),
                columns=[
                    column('asset', 'Asset', width=2.0, excel_width=32),
                    column('run_hours', 'Run Hours', FMT_NUMBER, width=1.3),
                ],
                chart=chart('bar', 'asset', 'run_hours', title='Utilisation by Asset'),
                totals={'run_hours': 'sum'},
                empty_text='No asset work log for the selected filters.',
            ),
            breakdown_section(
                header='Equipment Hours Split',
                rows=[
                    {'kind': 'Working', 'hours': equipment_totals['working_hours']},
                    {'kind': 'Idle', 'hours': equipment_totals['idle_hours']},
                    {'kind': 'Breakdown', 'hours': equipment_totals['breakdown_hours']},
                ],
                columns=[
                    column('kind', 'Hours', width=1.4, excel_width=22),
                    column('hours', 'Hours', FMT_NUMBER, width=1.3),
                ],
                chart=chart('donut', 'kind', 'hours', title='Working vs Lost Hours'),
                share_column='hours',
                totals={'hours': 'sum'},
                empty_text='No equipment log for the selected period.',
            ),
            table_section(
                header='Asset Work Logs',
                columns=WORK_LOG_COLUMNS,
                rows=work_log_rows,
                totals={'run_hours': 'sum'},
                empty_text='No asset work log for the selected filters.',
            ),
            table_section(
                header='Equipment Logs (site execution)',
                columns=EQUIPMENT_COLUMNS,
                rows=equipment_rows,
                totals={key: 'sum' for key in
                        ('working_hours', 'idle_hours', 'breakdown_hours',
                         'fuel_qty', 'fuel_cost', 'hire_cost', 'total_cost')},
                empty_text='No equipment log for the selected period.',
            ),
            table_section(
                header='Maintenance Work Orders',
                columns=WORK_ORDER_COLUMNS,
                rows=work_order_rows,
                totals={key: 'sum' for key in
                        ('downtime_hours', 'labor_cost', 'parts_cost',
                         'external_cost', 'total_cost')},
                empty_text='No maintenance work order for the selected period.',
            ),
            note_section(
                'Asset work logs and equipment logs are two different records — the first '
                'tracks a company asset\'s meter and run hours, the second a planning '
                'resource\'s working, idle and breakdown hours with fuel and hire cost '
                'attached. An owned machine can appear in both for the same period, so '
                'their hours are reported separately rather than summed; adding them would '
                'double-count the overlap. Maintenance work orders are dated on their '
                'scheduled date, so an order with no scheduled date falls outside every '
                'period window.',
                header='Why the hours are not added together',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _work_log_rows(logs):
        rows, hours = [], ZERO
        for log in logs:
            run = dec(log.run_hours)
            hours += run
            rows.append({
                'date': log.work_date,
                'asset': log.asset.name if log.asset_id else '—',
                'operator': (log.operator.employee_full_name
                             if log.operator_id else '—'),
                'start_meter': dec(log.start_meter),
                'end_meter': dec(log.end_meter),
                'run_hours': run,
                'cost_center': (log.cost_center.cost_center_name
                                if log.cost_center_id else '—'),
            })
        return rows, hours

    @staticmethod
    def _equipment_rows(logs):
        rows = []
        totals = {key: ZERO for key in
                  ('working_hours', 'idle_hours', 'breakdown_hours', 'fuel_qty',
                   'fuel_cost', 'hire_cost', 'total_cost')}
        for log in logs:
            working = dec(log.working_hours)
            idle = dec(log.idle_hours)
            breakdown = dec(log.breakdown_hours)
            fuel_cost = dec(log.fuel_cost)
            hire_cost = dec(log.hire_cost)
            row = {
                'date': log.log_date,
                'resource': log.resource.name if log.resource_id else '—',
                'working_hours': working,
                'idle_hours': idle,
                'breakdown_hours': breakdown,
                'availability_pct': pct(working, working + idle + breakdown),
                'fuel_qty': dec(log.fuel_qty),
                'fuel_cost': fuel_cost,
                'hire_cost': hire_cost,
                'total_cost': fuel_cost + hire_cost,
            }
            for key in totals:
                totals[key] += row[key]
            rows.append(row)
        return rows, totals

    @staticmethod
    def _work_order_rows(orders):
        rows, total = [], ZERO
        for order in orders:
            cost = (dec(order.labor_cost) + dec(order.parts_cost)
                    + dec(order.external_cost))
            total += cost
            rows.append({
                'wo_number': order.wo_number,
                'scheduled_date': order.scheduled_date,
                'asset': order.asset.name if order.asset_id else '—',
                'maintenance_type': order.get_maintenance_type_display(),
                'status': order.get_status_display(),
                'downtime_hours': dec(order.downtime_hours),
                'labor_cost': dec(order.labor_cost),
                'parts_cost': dec(order.parts_cost),
                'external_cost': dec(order.external_cost),
                'total_cost': cost,
            })
        return rows, total

    @staticmethod
    def _group(rows, key, metric):
        grouped = {}
        for row in rows:
            grouped[row[key]] = grouped.get(row[key], ZERO) + row[metric]
        return [{key: label, metric: value}
                for label, value in sorted(grouped.items(), key=lambda kv: kv[1],
                                           reverse=True)]
