"""
BOQ Management — BOQ Headers.

Every BOQ header for a company, optionally narrowed to one project — mirrors
``BOQHeaderUtils.fetch_boq_headers``'s filters and company/location scoping
exactly, so the report matches whichever page it is downloaded from (BOQ
Management's company-wide list, or a project's own BOQ list).
"""

from django.db.models import Count, Q

from project_management.boq_management.models import BOQHeader

from ..base import FMT_INT, BaseProjectReport, card, cards_section, column, fmt_int, info_section, table_section


class BOQHeaderReport(BaseProjectReport):

    REPORT_NAME = 'BOQ Headers'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'BOQ Headers'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        status = params.get('status')
        project_work_id = params.get('project_work_id')
        search = (params.get('search') or '').strip()

        queryset = BOQHeader.objects.select_related(
            'project', 'project__project_type', 'project_work',
        ).annotate(
            line_item_count=Count('boq_header_lineitems', distinct=True),
        ).filter(
            project__project_type__company__id=company.id,
            project__project_location__in=self.ctx.user_locations,
        )

        if project is not None:
            queryset = queryset.filter(project__project_code=project.project_code)
        if status:
            queryset = queryset.filter(status=status)
        if project_work_id:
            queryset = queryset.filter(project_work__project_work_id=project_work_id)
        if search:
            queryset = queryset.filter(Q(title__icontains=search))

        queryset = queryset.order_by('-pk')

        rows = [{
            'code': h.code,
            'title': h.title,
            'project_name': h.project.project_name,
            'project_work_name': h.project_work.project_work_name,
            'status': h.get_status_display(),
            'line_item_count': h.line_item_count,
        } for h in queryset]

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'status': status or 'All statuses',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total BOQ Headers', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Approved', fmt_int(sum(1 for r in rows if r['status'] == 'Approved')),
                     color='success', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='BOQ Headers',
                columns=[
                    column('code', 'Code', width=1.1, excel_width=20),
                    column('title', 'Title', width=1.5, excel_width=26),
                    column('project_name', 'Project', width=1.3, excel_width=24),
                    column('project_work_name', 'Work', width=1.3, excel_width=24),
                    column('status', 'Status', width=0.8, excel_width=14),
                    column('line_item_count', 'Line Items', FMT_INT, width=0.8),
                ],
                rows=rows,
                empty_text='No BOQ header found for the selected filters.',
            ),
        ]
        return {'company': company, 'sub_title': 'BOQ overview', 'sections': sections}
