"""
A3 — Requisition → PO Pipeline.

``RequisitionRaisedForPO`` by stage (PENDING / RFQ / PO_CREATED /
PO_APPROVED / CANCELLED), with age in stage — surfaces approval/RFQ
bottlenecks before an approved requisition even becomes a PO. Company scope
goes through the requisition's project (nullable — see ``domain.RAISE``).
"""

from django.db.models import Count
from django.utils.timezone import localtime, now

from ..base import (
    FMT_DATE, FMT_NUMBER, BaseProcurementReport,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, info_section, table_section,
)
from ..base.domain import scope_to_company

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('raise_no', 'Raise No', width=1.3, excel_width=22),
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('project', 'Project', width=1.2, excel_width=20),
    column('status', 'Stage', width=1.0, align='center', excel_width=16),
    column('created_at', 'Raised On', FMT_DATE, width=0.9),
    column('days_in_stage', 'Days in Stage', FMT_NUMBER, width=1.0),
    column('line_count', 'Lines', FMT_NUMBER, width=0.7),
]


class RequisitionPipelineReport(BaseProcurementReport):

    REPORT_NAME = 'Requisition -> PO Pipeline'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Requisition Pipeline'

    def build(self, params):
        from procurement.purchase_order.models import RequisitionRaisedForPO

        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        raise_status = params.get('raise_status')

        raises = scope_to_company(RequisitionRaisedForPO.objects.all(), company).select_related(
            'requisition_no', 'requisition_no__project',
        ).annotate(line_count=Count('requisition_line_items', distinct=True))
        if project:
            raises = raises.filter(requisition_no__project=project)
        if raise_status:
            raises = raises.filter(status=raise_status)
        else:
            raises = raises.exclude(status='CANCELLED')

        today = localtime(now()).date()
        total_count = raises.count()
        rows = []
        for r in raises.order_by('status', '-created_at')[:MAX_ROWS]:
            project_obj = r.requisition_no.project if r.requisition_no_id else None
            rows.append({
                'raise_no': r.raise_no,
                'requisition_no': getattr(r.requisition_no, 'requisition_no', '—'),
                'project': (project_obj.short_name or project_obj.project_name) if project_obj else '—',
                'status': r.get_status_display(),
                'created_at': r.created_at,
                'days_in_stage': (today - r.created_at.date()).days,
                'line_count': r.line_count,
            })
        truncated = total_count > len(rows)

        by_stage = list(
            raises.values('status').annotate(count=Count('id')).order_by('-count')
        )
        status_labels = dict(RequisitionRaisedForPO.RAISED_FOR_PO_STATUS)
        for row in by_stage:
            row['stage'] = status_labels.get(row['status'], row['status'])

        oldest_pending = raises.filter(status='PENDING').order_by('created_at').first()
        oldest_days = (today - oldest_pending.created_at.date()).days if oldest_pending else 0

        info = {
            'company': company.company_name,
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'stage_filter': raise_status or 'All Active Stages (excl. Cancelled)',
            'total_in_pipeline': fmt_int(total_count),
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching raises.'

        sections = [
            cards_section([
                card('In Pipeline', fmt_int(total_count), color='primary', fmt='int'),
                card('Oldest Pending (Days)', fmt_int(oldest_days), color='warning', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Stage',
                rows=by_stage,
                columns=[
                    column('stage', 'Stage', width=1.5, excel_width=22),
                    column('count', 'Count', FMT_NUMBER, width=1.0),
                ],
                chart=chart('donut', 'stage', 'count', title='Pipeline by Stage'),
                totals={'count': 'sum'},
            ),
            table_section(
                header='Requisition -> PO Pipeline — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'line_count': 'sum'},
                empty_text='No requisitions are currently in the PO pipeline for the selected filters.',
            ),
        ]

        sub_title = f'As at {fmt_date(today)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
