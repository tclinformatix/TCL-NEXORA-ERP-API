"""
B1 — Requisition Approval Status.

Who each submitted requisition is currently sitting with. ``ERPSignatoryApproval``
is a GenericFK — reached only via ``signatory_approvals_for`` (see
``reports.base.domain``), never a lookup path. Only the lowest-sequence
``Pending`` row per requisition is "current" — higher-sequence rows exist but
cannot yet be actioned (``ERPSignatoryApproval.can_be_actioned_by``).
"""

from datetime import datetime

from django.utils import timezone

from requisition_management.models import Requisition

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseRequisitionReport,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, info_section, table_section,
)
from ..base.domain import signatory_approvals_for

AGING_BUCKETS = [(0, 2, '0-2 days'), (3, 5, '3-5 days'), (6, 10, '6-10 days'), (11, None, '10+ days')]

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.4, excel_width=22),
    column('project', 'Project', width=1.5, excel_width=24),
    column('submitted_date', 'Submitted', FMT_DATE, width=0.9),
    column('layer', 'Layer', FMT_INT, width=0.6, align='center'),
    column('layer_name', 'Layer Name', width=1.3, excel_width=22),
    column('approver', 'Approver', width=1.4, excel_width=22),
    column('days_pending', 'Days Pending', FMT_INT, width=1.0),
    column('aging_bucket', 'Aging', width=0.9, align='center', excel_width=14),
    column('value', 'Value', FMT_MONEY, width=1.1),
]


def _aging_bucket(days):
    for lo, hi, label in AGING_BUCKETS:
        if hi is None or days <= hi:
            if days >= lo:
                return label
    return AGING_BUCKETS[-1][2]


class ApprovalStatusReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Approval Status'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Approval Status'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        approver = ctx.resolve_employee(params, company, key='approver')

        requisitions = ctx.base_queryset(company).filter(requisition_status='SUBMITTED')
        if project:
            requisitions = requisitions.filter(project=project)

        approvals = list(
            signatory_approvals_for(requisitions, current_round_only=True)
            .filter(status='Pending')
            .select_related('layer')
            .order_by('task_object_id', 'sequence'))

        # Keep only the lowest-sequence Pending row per requisition — the one
        # currently actionable; later layers are queued behind it.
        current_by_task = {}
        for approval in approvals:
            if approval.task_object_id not in current_by_task:
                current_by_task[approval.task_object_id] = approval

        req_map = {str(req.pk): req for req in requisitions}
        now = timezone.now()

        if approver:
            filtered_ids = {
                key for key, appr in current_by_task.items()
                if appr.role_approvers.filter(pk=approver.pk).exists()
                or appr.approver_employee_id == approver.pk
            }
            current_by_task = {k: v for k, v in current_by_task.items() if k in filtered_ids}

        rows = []
        total_days = 0
        over_5 = 0
        for task_id, approval in current_by_task.items():
            req = req_map.get(task_id)
            if req is None:
                continue
            since = approval.created_at or now
            days_pending = (now - since).days
            total_days += days_pending
            if days_pending > 5:
                over_5 += 1
            approver_name = approval.approver_name or ', '.join(
                approval.role_approvers.values_list('employee_full_name', flat=True)) or '—'
            rows.append({
                'requisition_no': req.requisition_no,
                'project': req.project.short_name or req.project.project_name,
                'submitted_date': req.submitted_at.date() if req.submitted_at else None,
                'layer': approval.sequence,
                'layer_name': getattr(approval.layer, 'name', None) or approval.role_type or '—',
                'approver': approver_name,
                'days_pending': days_pending,
                'aging_bucket': _aging_bucket(days_pending),
                'value': req.total_amount,
            })

        rows.sort(key=lambda r: r['days_pending'], reverse=True)

        pending_count = len(rows)
        avg_days = (total_days / pending_count) if pending_count else 0

        by_bucket = {}
        for row in rows:
            entry = by_bucket.setdefault(row['aging_bucket'], {'bucket': row['aging_bucket'], 'count': 0})
            entry['count'] += 1
        by_approver = {}
        for row in rows:
            entry = by_approver.setdefault(row['approver'], {'approver': row['approver'], 'count': 0})
            entry['count'] += 1

        info = {
            'company': company.company_name,
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'approver': getattr(approver, 'employee_full_name', None) or 'All Approvers',
            'as_of': fmt_date(now.date()),
        }

        sections = [
            cards_section([
                card('Pending Approvals', fmt_int(pending_count), color='primary', fmt=FMT_INT),
                card('Avg Days Pending', f'{avg_days:.1f}', color='info'),
                card('Over 5 Days', fmt_int(over_5), color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Aging Bucket',
                rows=list(by_bucket.values()),
                columns=[column('bucket', 'Aging', width=1.2, excel_width=16),
                        column('count', 'Requisitions', FMT_INT, width=1.0)],
                chart=chart('donut', 'bucket', 'count', title='Pending by Aging'),
                totals={'count': 'sum'},
            ),
            breakdown_section(
                header='By Approver',
                rows=sorted(by_approver.values(), key=lambda r: -r['count']),
                columns=[column('approver', 'Approver', width=1.6, excel_width=24),
                        column('count', 'Pending', FMT_INT, width=1.0)],
                chart=chart('bar', 'approver', 'count', title='Pending by Approver'),
                totals={'count': 'sum'},
            ),
            table_section(
                header='Currently Pending — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'value': 'sum'},
                empty_text='No requisitions are currently awaiting approval.',
            ),
        ]

        return {'company': company, 'sub_title': 'As at ' + fmt_date(now.date()), 'sections': sections}
