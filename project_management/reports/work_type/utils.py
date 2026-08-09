"""
Masters — Work Types.

Every work type configured for a company (optionally narrowed to one project),
and how many work breakdowns are built on each — mirrors the filters and
company/location scoping of ``WorkTypeUtils.fetch_work_types`` exactly, so the
report never disagrees with the Work Type list page.
"""

from django.db.models import Count, Q

from project_management.models import WorkType

from ..base import BaseProjectReport, FMT_INT, card, cards_section, column, fmt_int, info_section, table_section


class WorkTypeReport(BaseProjectReport):

    REPORT_NAME = 'Work Types'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Work Types'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        search = (params.get('search') or '').strip()

        queryset = WorkType.objects.filter(
            company__id=company.id,
            project__project_location__in=self.ctx.user_locations,
        ).select_related('company', 'project').annotate(
            breakdown_count=Count('workbreakdown', distinct=True),
        ).order_by('work_type')

        if project is not None:
            queryset = queryset.filter(project__project_code=project.project_code)

        if search:
            queryset = queryset.filter(
                Q(work_type__icontains=search) | Q(project__project_code=search)
            )

        rows = [{
            'work_type': wt.work_type,
            'project_name': wt.project.project_name if wt.project else '—',
            'project_code': wt.project.project_code if wt.project else '—',
            'company_name': wt.company.company_name,
            'breakdown_count': wt.breakdown_count,
        } for wt in queryset]

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Work Types', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Work Types',
                columns=[
                    column('work_type', 'Work Type', width=1.4, excel_width=24),
                    column('project_name', 'Project', width=1.4, excel_width=24),
                    column('project_code', 'Project Code', width=1.0, excel_width=16),
                    column('company_name', 'Company', width=1.2, excel_width=20),
                    column('breakdown_count', 'Work Breakdowns', FMT_INT, width=1.0),
                ],
                rows=rows,
                empty_text='No work type configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
