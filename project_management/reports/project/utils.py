"""
Masters — Projects.

Every project configured for a company — type, location, manager, value and
how many works are under it — mirrors ``ProjectUtils.fetch_projects``'s filters
and company/location scoping exactly.
"""

from django.db.models import Count, Q

from project_management.models import Project

from ..base import (
    FMT_INT, FMT_MONEY, BaseProjectReport, card, cards_section, column, fmt_int, info_section, table_section,
)


class ProjectReport(BaseProjectReport):

    REPORT_NAME = 'Projects'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Projects'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project_type_id = params.get('project_type')
        location_id = params.get('location')
        manager_id = params.get('manager')
        search = (params.get('search') or '').strip()

        queryset = Project.objects.filter(
            project_type__company__id=company.id,
            project_location__in=self.ctx.user_locations,
        ).select_related('project_type', 'project_location', 'manager').annotate(
            works_count=Count('works', distinct=True),
        ).order_by('-created_at')

        if project_type_id:
            queryset = queryset.filter(project_type__id=project_type_id)
        if location_id:
            queryset = queryset.filter(project_location__id=location_id)
        if manager_id:
            queryset = queryset.filter(manager__employee_id=manager_id)
        if search:
            queryset = queryset.filter(
                Q(project_name__icontains=search) | Q(project_code__icontains=search)
                | Q(short_name__icontains=search)
            )

        rows = [{
            'project_code': p.project_code,
            'project_name': p.project_name,
            'short_name': p.short_name or '—',
            'project_type': p.project_type.type_name if p.project_type else '—',
            'location': p.project_location.location_name if p.project_location else '—',
            'manager': p.manager.employee_full_name if p.manager else '—',
            'project_value': p.project_value,
            'works_count': p.works_count,
        } for p in queryset]

        info = {
            'company': company.company_name,
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Projects', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Total Works', fmt_int(sum(r['works_count'] for r in rows)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Projects',
                columns=[
                    column('project_code', 'Project Code', width=1.1, excel_width=18),
                    column('project_name', 'Project Name', width=1.6, excel_width=28),
                    column('short_name', 'Short Name', width=0.9, excel_width=16),
                    column('project_type', 'Type', width=1.0, excel_width=18),
                    column('location', 'Location', width=1.1, excel_width=20),
                    column('manager', 'Manager', width=1.2, excel_width=22),
                    column('project_value', 'Project Value', FMT_MONEY, width=1.1),
                    column('works_count', 'Works', FMT_INT, width=0.7),
                ],
                rows=rows,
                totals={'project_value': 'sum'},
                empty_text='No project configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
