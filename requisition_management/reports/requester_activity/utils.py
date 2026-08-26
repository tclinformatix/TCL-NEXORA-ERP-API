"""
E5 — Requester & Department Activity.

Volume and value by requester and department, with approval rate, rejection
rate and average turnaround time per requester — who is requisitioning, and
how their requests tend to resolve.
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('requester', 'Requester', width=1.5, excel_width=24),
    column('department', 'Department', width=1.3, excel_width=20),
    column('count', 'Requisitions', FMT_INT, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.1),
    column('approved', 'Approved', FMT_INT, width=0.9),
    column('rejected', 'Rejected', FMT_INT, width=0.9),
    column('approval_rate', 'Approval Rate', FMT_PERCENT, width=1.0),
    column('avg_tat_days', 'Avg TAT (Days)', width=1.0),
]


class RequesterActivityReport(BaseRequisitionReport):

    REPORT_NAME = 'Requester & Department Activity'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Requester Activity'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        date_from, date_to = ctx.date_range(params, default_days=window_days('requester-activity'))

        requisitions = ctx.base_queryset(company).filter(
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)
        if requester:
            requisitions = requisitions.filter(requested_by=requester)

        by_requester = {}
        for req in requisitions:
            emp = req.requested_by
            key = emp.pk if emp else 'unknown'
            entry = by_requester.setdefault(key, {
                'requester': getattr(emp, 'employee_full_name', None) or 'Unknown',
                'department': getattr(emp, 'employee_department_name', None) or '—',
                'count': 0, 'value': ZERO, 'approved': 0, 'rejected': 0, 'tat_total': 0, 'tat_count': 0,
            })
            entry['count'] += 1
            entry['value'] += req.total_amount or ZERO
            if req.requisition_status == 'APPROVED' or req.requisition_status == 'RECIEVED':
                entry['approved'] += 1
                if req.requisition_approval_date and req.submitted_at:
                    entry['tat_total'] += (req.requisition_approval_date.date() - req.submitted_at.date()).days
                    entry['tat_count'] += 1
            elif req.requisition_status == 'REJECTED':
                entry['rejected'] += 1

        rows = []
        for entry in by_requester.values():
            decided = entry['approved'] + entry['rejected']
            approval_rate = (entry['approved'] / decided * 100) if decided else 0
            avg_tat = (entry['tat_total'] / entry['tat_count']) if entry['tat_count'] else 0
            rows.append({
                'requester': entry['requester'],
                'department': entry['department'],
                'count': entry['count'],
                'value': entry['value'],
                'approved': entry['approved'],
                'rejected': entry['rejected'],
                'approval_rate': approval_rate,
                'avg_tat_days': f'{avg_tat:.1f}',
            })
        rows.sort(key=lambda r: -r['count'])

        by_department = {}
        for row in rows:
            entry = by_department.setdefault(row['department'], {'department': row['department'], 'count': 0, 'value': ZERO})
            entry['count'] += row['count']
            entry['value'] += row['value']

        total_count = sum(r['count'] for r in rows)
        total_value = sum((r['value'] for r in rows), ZERO)

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
        }

        sections = [
            cards_section([
                card('Requisitions', fmt_int(total_count), color='primary', fmt=FMT_INT),
                card('Total Value', fmt_number(total_value), color='success'),
                card('Requesters', fmt_int(len(rows)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Department',
                rows=sorted(by_department.values(), key=lambda r: -r['value']),
                columns=[column('department', 'Department', width=1.6, excel_width=24),
                        column('count', 'Requisitions', FMT_INT, width=1.0),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'department', 'value', title='Value by Department'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Requester Activity — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'count': 'sum', 'value': 'sum', 'approved': 'sum', 'rejected': 'sum'},
                empty_text='No requisitions match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
