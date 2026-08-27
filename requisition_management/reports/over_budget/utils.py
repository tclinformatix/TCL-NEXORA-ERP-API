"""
C2 — Over-Budget Exception.

Requisition lines committed beyond the remaining BOQ budget quantity —
``remaining_quantity_on_requisition_date < 0``. A warning, not a block:
``submit_requisition`` records over-budget as a warning and proceeds, so this
report is how the exception actually gets reviewed.
"""

from django.db.models import Q

from requisition_management.models import RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('project', 'Project', width=1.4, excel_width=22),
    column('division', 'Division', width=1.2, excel_width=18),
    column('item', 'Item', width=1.5, excel_width=26),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=0.9),
    column('total_req_qty', 'Total Req. Qty', FMT_NUMBER, width=1.0),
    column('excess_qty', 'Excess Qty', FMT_NUMBER, width=1.0),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('excess_value', 'Excess Value', FMT_MONEY, width=1.1),
    column('requester', 'Requester', width=1.2, excel_width=20),
]


class OverBudgetReport(BaseRequisitionReport):

    REPORT_NAME = 'Over-Budget Exception'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Over-Budget Exception'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        date_from, date_to = ctx.date_range(params, default_days=window_days('over-budget'))

        requisitions = ctx.base_queryset(company).filter(
            requisition_status__in=['SUBMITTED', 'APPROVED', 'RECIEVED'],
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)
        if requester:
            requisitions = requisitions.filter(requested_by=requester)

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions,
                        requisition_item_type='BUDGETED_BOQ_ITEMS',
                        remaining_quantity_on_requisition_date__lt=0)
                .select_related('requisition', 'requisition__project', 'requisition__requested_by',
                                'project_work', 'requisition_item', 'unit')
                .order_by('remaining_quantity_on_requisition_date'))

        rows = []
        total_excess_value = ZERO
        for line in lines:
            req = line.requisition
            excess_qty = -(line.remaining_quantity_on_requisition_date or ZERO)
            excess_value = excess_qty * (line.unit_price or ZERO)
            total_excess_value += excess_value
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'division': line.project_work.project_work_name if line.project_work_id else '—',
                'item': line.requisition_item.name,
                'req_qty': line.requisition_quantity,
                'total_req_qty': line.total_committed_quantity_on_requisition_date,
                'excess_qty': excess_qty,
                'unit_price': line.unit_price,
                'excess_value': excess_value,
                'requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
            })

        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'lines': 0, 'value': ZERO})
            entry['lines'] += 1
            entry['value'] += row['excess_value']

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
        }

        sections = [
            cards_section([
                card('Over-Budget Lines', fmt_int(len(rows)), color='danger', fmt=FMT_INT),
                card('Total Excess Value', fmt_number(total_excess_value), color='warning', excel_sum='excess_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Project',
                rows=sorted(by_project.values(), key=lambda r: -r['value']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('lines', 'Lines', width=0.8),
                        column('value', 'Excess Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Excess Value by Project'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Over-Budget Lines — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'excess_qty': 'sum', 'excess_value': 'sum'},
                empty_text='No requisition lines currently exceed their BOQ budget.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
