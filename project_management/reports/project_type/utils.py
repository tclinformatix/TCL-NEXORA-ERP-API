"""
Masters — Project Types.

Every project type configured for a company and how many projects are
classified under each — mirrors ``ProjectTypeUtils.fetch_project_types``'s
filters and company/location scoping exactly.
"""

from django.db.models import Count, Q

from project_management.models import ProjectType

from ..base import FMT_INT, BaseProjectReport, card, cards_section, column, fmt_int, info_section, table_section


class ProjectTypeReport(BaseProjectReport):

    REPORT_NAME = 'Project Types'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Project Types'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        search = (params.get('search') or '').strip()

        queryset = ProjectType.objects.filter(
            company__id=company.id,
            project__project_location__in=self.ctx.user_locations,
        ).select_related('company').annotate(
            project_count=Count('project', distinct=True),
        ).order_by('-created_at').distinct()

        if search:
            queryset = queryset.filter(
                Q(company__company_name__icontains=search) | Q(type_name__icontains=search)
            )

        rows = [{
            'type_name': pt.type_name,
            'company_name': pt.company.company_name,
            'project_count': pt.project_count,
        } for pt in queryset]

        info = {
            'company': company.company_name,
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Project Types', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Project Types',
                columns=[
                    column('type_name', 'Type Name', width=1.6, excel_width=26),
                    column('company_name', 'Company', width=1.4, excel_width=24),
                    column('project_count', 'Projects Using This Type', FMT_INT, width=1.2),
                ],
                rows=rows,
                empty_text='No project type configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
