"""
Masters — Work Breakdowns.

The full work-breakdown structure configured for a company (optionally
narrowed to one project or work type) — every node, not just the root level
the tree UI lazy-loads, since a report exists to show everything at once. Each
row carries its parent so the hierarchy is still legible flattened.
"""

from django.db.models import Q

from project_management.models import WorkBreakdown

from ..base import FMT_INT, card, cards_section, column, fmt_int, info_section, table_section, BaseProjectReport


class WorkBreakdownReport(BaseProjectReport):

    REPORT_NAME = 'Work Breakdowns'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Work Breakdowns'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        work_type_id = params.get('work_type_id')
        search = (params.get('search') or '').strip()

        queryset = WorkBreakdown.objects.filter(
            work_type__company__id=company.id,
            work_type__project__project_location__in=self.ctx.user_locations,
        ).select_related('work_type', 'work_type__company', 'work_type__project', 'parent').order_by(
            'work_type__work_type', 'name',
        )

        if project is not None:
            queryset = queryset.filter(work_type__project__project_code=project.project_code)
        if work_type_id:
            queryset = queryset.filter(work_type_id=work_type_id)
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(code__icontains=search)
                | Q(work_type__work_type__icontains=search)
            )

        rows = [{
            'name': wb.name,
            'code': wb.code,
            'parent_name': wb.parent.name if wb.parent else '—',
            'work_type': wb.work_type.work_type,
            'project_name': wb.work_type.project.project_name if wb.work_type.project else '—',
        } for wb in queryset]

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Work Breakdowns', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Root Items', fmt_int(sum(1 for r in rows if r['parent_name'] == '—')),
                     color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Work Breakdowns',
                columns=[
                    column('name', 'Name', width=1.4, excel_width=24),
                    column('code', 'Code', width=1.0, excel_width=18),
                    column('parent_name', 'Parent', width=1.2, excel_width=20),
                    column('work_type', 'Work Type', width=1.2, excel_width=20),
                    column('project_name', 'Project', width=1.2, excel_width=22),
                ],
                rows=rows,
                empty_text='No work breakdown configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
