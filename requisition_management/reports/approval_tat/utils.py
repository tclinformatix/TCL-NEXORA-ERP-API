"""
B2 — Approval Cycle Time (TAT).

Turnaround time from submission to approval, per requisition, with the
current round's per-layer dwell time averaged in. Only requisitions that have
actually been approved in the period carry a TAT — a still-pending one has no
completed cycle to measure yet (see the Approval Status report for those).
"""

import statistics

from ..base import (
    FMT_DATE, FMT_INT, BaseRequisitionReport,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, info_section, table_section,
)
from ..catalogue.registry import window_days
from ..base.domain import signatory_approvals_for

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.4, excel_width=22),
    column('project', 'Project', width=1.5, excel_width=24),
    column('submitted_at', 'Submitted', FMT_DATE, width=0.9),
    column('approved_at', 'Approved', FMT_DATE, width=0.9),
    column('tat_days', 'TAT (Days)', FMT_INT, width=1.0),
    column('layers', 'Layers', FMT_INT, width=0.7, align='center'),
    column('final_approver', 'Final Approver', width=1.4, excel_width=22),
]


class ApprovalTATReport(BaseRequisitionReport):

    REPORT_NAME = 'Approval Cycle Time (TAT)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Approval TAT'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        approver = ctx.resolve_employee(params, company, key='approver')
        date_from, date_to = ctx.date_range(params, default_days=window_days('approval-tat'))

        requisitions = (ctx.base_queryset(company)
                        .filter(requisition_status__in=['APPROVED', 'RECIEVED'],
                                requisition_approval_date__date__gte=date_from,
                                requisition_approval_date__date__lte=date_to,
                                submitted_at__isnull=False))
        if project:
            requisitions = requisitions.filter(project=project)

        req_list = list(requisitions)
        approvals = list(
            signatory_approvals_for(requisitions, current_round_only=True)
            .exclude(status='Pending').select_related('layer')
            .order_by('task_object_id', 'sequence'))

        by_task = {}
        for approval in approvals:
            by_task.setdefault(approval.task_object_id, []).append(approval)

        rows = []
        tats = []
        for req in req_list:
            layers = by_task.get(str(req.pk), [])
            if approver and not any(
                l.role_approvers.filter(pk=approver.pk).exists() or l.approver_employee_id == approver.pk
                for l in layers
            ):
                continue
            tat_days = (req.requisition_approval_date.date() - req.submitted_at.date()).days
            tats.append(tat_days)
            final_layer = layers[-1] if layers else None
            final_approver = ''
            if final_layer:
                final_approver = final_layer.approver_name or final_layer.action_by_name or '—'
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'submitted_at': req.submitted_at.date(),
                'approved_at': req.requisition_approval_date.date(),
                'tat_days': tat_days,
                'layers': len(layers) or 1,
                'final_approver': final_approver or '—',
            })

        rows.sort(key=lambda r: -r['tat_days'])

        avg_tat = statistics.fmean(tats) if tats else 0
        median_tat = statistics.median(tats) if tats else 0
        longest = max(tats) if tats else 0

        by_project = {}
        for row in rows:
            entry = by_project.setdefault(row['project'], {'project': row['project'], 'count': 0, 'total_tat': 0})
            entry['count'] += 1
            entry['total_tat'] += row['tat_days']
        for entry in by_project.values():
            entry['avg_tat'] = round(entry['total_tat'] / entry['count'], 1) if entry['count'] else 0

        by_approver = {}
        for row in rows:
            key = row['final_approver']
            entry = by_approver.setdefault(key, {'approver': key, 'count': 0, 'total_tat': 0})
            entry['count'] += 1
            entry['total_tat'] += row['tat_days']
        for entry in by_approver.values():
            entry['avg_tat'] = round(entry['total_tat'] / entry['count'], 1) if entry['count'] else 0

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Approval Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'approver': getattr(approver, 'employee_full_name', None) or 'All Approvers',
        }

        sections = [
            cards_section([
                card('Approved in Period', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Avg TAT (Days)', f'{avg_tat:.1f}', color='info'),
                card('Median TAT (Days)', f'{median_tat:.1f}', color='success'),
                card('Longest TAT (Days)', fmt_int(longest), color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Avg TAT by Project',
                rows=sorted(by_project.values(), key=lambda r: -r['avg_tat']),
                columns=[column('project', 'Project', width=1.6, excel_width=24),
                        column('count', 'Approved', FMT_INT, width=0.9),
                        column('avg_tat', 'Avg TAT (Days)', width=1.1)],
                chart=chart('bar', 'project', 'avg_tat', title='Avg TAT by Project'),
                totals={'count': 'sum'},
            ),
            breakdown_section(
                header='Avg TAT by Final Approver',
                rows=sorted(by_approver.values(), key=lambda r: -r['avg_tat']),
                columns=[column('approver', 'Approver', width=1.6, excel_width=24),
                        column('count', 'Approved', FMT_INT, width=0.9),
                        column('avg_tat', 'Avg TAT (Days)', width=1.1)],
                chart=chart('bar', 'approver', 'avg_tat', title='Avg TAT by Approver'),
                totals={'count': 'sum'},
            ),
            table_section(
                header='Approval TAT — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'tat_days': 'sum'},
                empty_text='No requisitions were approved in the selected period.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
