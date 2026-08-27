"""
B3 — Rejected Requisition Register.

Every rejected requisition with who rejected it, the stated reason, value
forgone, and whether it was later reopened and resubmitted — detected from
``ERPSignatoryApproval.all_objects`` carrying more than one submission round
for the task, since a reopen (``Requisition.can_reopen`` → resubmit) always
starts a new round.
"""

import datetime

from django.db.models import Max, Q

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.4, excel_width=22),
    column('project', 'Project', width=1.5, excel_width=24),
    column('rejected_by', 'Rejected By', width=1.2, excel_width=20),
    column('rejected_at', 'Rejected At', FMT_DATE, width=1.0),
    column('reason', 'Reason', width=1.8, excel_width=32),
    column('value', 'Value Forgone', FMT_MONEY, width=1.1),
    column('reopened', 'Reopened', width=0.8, align='center', excel_width=12),
]


def _reopened_map(company_ct, ids):
    from system_manager.signatory_layer.models import ERPSignatoryApproval

    rows = (ERPSignatoryApproval.all_objects
           .filter(task_content_type=company_ct, task_object_id__in=ids)
           .values('task_object_id').annotate(max_round=Max('submission_round')))
    return {row['task_object_id']: row['max_round'] > 1 for row in rows}


class RejectedRegisterReport(BaseRequisitionReport):

    REPORT_NAME = 'Rejected Requisition Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Rejected Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        date_from, date_to = ctx.date_range(params, default_days=window_days('rejected-register'))

        requisitions = (ctx.base_queryset(company)
                        .filter(requisition_status='REJECTED',
                                rejected_at__date__gte=date_from, rejected_at__date__lte=date_to)
                        .select_related('rejected_by'))
        if project:
            requisitions = requisitions.filter(project=project)
        if requester:
            requisitions = requisitions.filter(requested_by=requester)

        search = (params.get('search') or '').strip()
        if search:
            requisitions = requisitions.filter(
                Q(requisition_no__icontains=search) | Q(rejection_reason__icontains=search))

        req_list = list(requisitions)

        from django.contrib.contenttypes.models import ContentType
        from requisition_management.models import Requisition
        content_type = ContentType.objects.get_for_model(Requisition)
        reopened_map = _reopened_map(content_type, [str(req.pk) for req in req_list])

        rows = []
        for req in req_list:
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'rejected_by': getattr(req.rejected_by, 'employee_full_name', None) or '—',
                'rejected_at': req.rejected_at.date() if req.rejected_at else None,
                'reason': req.rejection_reason or '—',
                'value': req.total_amount,
                'reopened': 'Yes' if reopened_map.get(str(req.pk)) else 'No',
            })
        rows.sort(key=lambda r: r['rejected_at'] or datetime.date.min, reverse=True)

        total_value = sum((req.total_amount for req in req_list), ZERO)
        reopened_count = sum(1 for r in rows if r['reopened'] == 'Yes')

        by_rejector = {}
        for row in rows:
            entry = by_rejector.setdefault(row['rejected_by'], {'rejected_by': row['rejected_by'], 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += row['value']

        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += row['value']

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Rejected Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
            'search': params.get('search') or '—',
        }

        sections = [
            cards_section([
                card('Rejected Requisitions', fmt_int(len(rows)), color='danger', fmt=FMT_INT),
                card('Value Forgone', fmt_number(total_value), color='warning', excel_sum='value'),
                card('Reopened', fmt_int(reopened_count), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Rejector',
                rows=sorted(by_rejector.values(), key=lambda r: -r['count']),
                columns=[column('rejected_by', 'Rejected By', width=1.4, excel_width=22),
                        column('count', 'Count', FMT_INT, width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'rejected_by', 'value', title='Value by Rejector'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Project',
                rows=sorted(by_project.values(), key=lambda r: -r['value']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('count', 'Count', FMT_INT, width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Value by Project'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Rejected Requisitions — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'value': 'sum'},
                empty_text='No requisitions were rejected in the selected period.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
