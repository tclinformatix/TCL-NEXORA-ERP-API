"""
B4 — Overdue & Pending Delivery.

Requisitions whose required-by date has passed while still SUBMITTED or
APPROVED — the same definition ``RequisitionUtils.get_fetch_statistics`` uses
for its ``overdue_stats`` block, extended here with per-row aging and value
at risk.
"""

from datetime import date

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)

AGING_BUCKETS = [(0, 7, '1-7 days'), (8, 30, '8-30 days'), (31, None, '30+ days')]

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.4, excel_width=22),
    column('project', 'Project', width=1.5, excel_width=24),
    column('requester', 'Requester', width=1.2, excel_width=20),
    column('required_by_date', 'Required By', FMT_DATE, width=0.9),
    column('days_overdue', 'Days Overdue', FMT_INT, width=1.0),
    column('aging_bucket', 'Aging', width=0.9, align='center', excel_width=14),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('value', 'Value', FMT_MONEY, width=1.1),
]


def _aging_bucket(days):
    for lo, hi, label in AGING_BUCKETS:
        if (hi is None or days <= hi) and days >= lo:
            return label
    return AGING_BUCKETS[-1][2]


class OverdueReport(BaseRequisitionReport):

    REPORT_NAME = 'Overdue & Pending Delivery'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Overdue Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        today = date.today()

        requisitions = (ctx.base_queryset(company)
                        .filter(requisition_status__in=['SUBMITTED', 'APPROVED'],
                                required_by_date__lt=today))
        if project:
            requisitions = requisitions.filter(project=project)
        if cost_center:
            requisitions = requisitions.filter(cost_center=cost_center)
        if requester:
            requisitions = requisitions.filter(requested_by=requester)

        req_list = list(requisitions)

        rows = []
        for req in req_list:
            days_overdue = (today - req.required_by_date).days
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
                'required_by_date': req.required_by_date,
                'days_overdue': days_overdue,
                'aging_bucket': _aging_bucket(days_overdue),
                'status': req.get_requisition_status_display(),
                'value': req.total_amount,
            })
        rows.sort(key=lambda r: -r['days_overdue'])

        total_value = sum((req.total_amount for req in req_list), ZERO)
        avg_days = (sum(r['days_overdue'] for r in rows) / len(rows)) if rows else 0

        by_bucket = {}
        for row in rows:
            entry = by_bucket.setdefault(row['aging_bucket'], {'bucket': row['aging_bucket'], 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += row['value']
        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += row['value']

        info = {
            'company': company.company_name,
            'as_of': fmt_date(today),
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
        }

        sections = [
            cards_section([
                card('Overdue Requisitions', fmt_int(len(rows)), color='danger', fmt=FMT_INT),
                card('Value at Risk', fmt_number(total_value), color='warning', excel_sum='value'),
                card('Avg Days Overdue', f'{avg_days:.1f}', color='info'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Aging Bucket',
                rows=list(by_bucket.values()),
                columns=[column('bucket', 'Aging', width=1.2, excel_width=16),
                        column('count', 'Requisitions', FMT_INT, width=0.9),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'bucket', 'value', title='Value at Risk by Aging'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Project',
                rows=sorted(by_project.values(), key=lambda r: -r['value']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('count', 'Requisitions', FMT_INT, width=0.9),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Value at Risk by Project'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Overdue Requisitions — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'value': 'sum'},
                empty_text='No requisitions are currently overdue.',
            ),
        ]

        return {'company': company, 'sub_title': 'As at ' + fmt_date(today), 'sections': sections}
