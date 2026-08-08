"""
Project Works.

Every work under a company's projects — status, expected delivery and whether
it is overdue — mirrors ``ProjectWorkUtils.fetch_project_works``'s filters and
company/location scoping exactly. Accepts an optional ``project_code`` so the
same report serves the standalone Project Works list page (company-wide) and,
scoped to one project, the Project detail page's Works section.
"""

from datetime import date

from django.db.models import Q

from project_management.models import ProjectWorks

from ..base import FMT_DATE, FMT_INT, BaseProjectReport, card, cards_section, column, fmt_int, info_section, table_section

_CLOSED_STATUSES = {'completed', 'closed', 'cancelled'}


class ProjectWorksReport(BaseProjectReport):

    REPORT_NAME = 'Project Works'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Project Works'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project_code = params.get('project_code') or params.get('project')
        status = params.get('status')
        parent_work = params.get('parent_work')
        search = (params.get('search') or '').strip()

        queryset = ProjectWorks.objects.select_related(
            'project', 'project__project_type', 'parent_work',
        ).filter(project__project_location__in=self.ctx.user_locations)

        if project_code:
            queryset = queryset.filter(
                project__project_type__company__id=company.id, project__project_code=project_code,
            )
        else:
            queryset = queryset.filter(project__project_type__company__id=company.id)

        if status:
            queryset = queryset.filter(project_work_status=status)
        if parent_work:
            queryset = queryset.filter(parent_work__project_work_id=parent_work)
        if search:
            queryset = queryset.filter(
                Q(project_work_name__icontains=search) | Q(project__project_code__icontains=search)
            )

        queryset = queryset.order_by('-created_at')

        today = date.today()
        rows = []
        for work in queryset:
            is_overdue = bool(
                work.expected_delivery_date and work.expected_delivery_date < today
                and work.project_work_status not in _CLOSED_STATUSES
            )
            rows.append({
                'project_work_id': work.project_work_id,
                'project_work_name': work.project_work_name,
                'project_name': work.project.project_name,
                'project_code': work.project.project_code,
                'parent_work_name': work.parent_work.project_work_name if work.parent_work else '—',
                'status': work.get_project_work_status_display(),
                'expected_delivery_date': work.expected_delivery_date,
                'overdue': 'Yes' if is_overdue else 'No',
            })

        info = {
            'company': company.company_name,
            'project': project_code or 'All projects',
            'status': status or 'All statuses',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Works', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Overdue', fmt_int(sum(1 for r in rows if r['overdue'] == 'Yes')),
                     color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Project Works',
                columns=[
                    column('project_work_id', 'Work ID', width=1.0, excel_width=18),
                    column('project_work_name', 'Work Name', width=1.5, excel_width=26),
                    column('project_name', 'Project', width=1.3, excel_width=24),
                    column('parent_work_name', 'Parent Work', width=1.2, excel_width=22),
                    column('status', 'Status', width=0.9, excel_width=16),
                    column('expected_delivery_date', 'Expected Delivery', FMT_DATE, width=1.0),
                    column('overdue', 'Overdue', width=0.7, align='center'),
                ],
                rows=rows,
                empty_text='No project work found for the selected filters.',
            ),
        ]
        return {'company': company, 'sub_title': 'Work status overview', 'sections': sections}
