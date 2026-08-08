"""
Budget Management — Budget Headers.

Every budget header for a company, optionally narrowed to one project or BOQ
header — mirrors ``BOQBudgetingHeaderUtils.fetch_boq_budgeting_headers``'s
filters and company/location scoping exactly.
"""

from django.db.models import Q

from project_management.budgeting_and_estimation.models import BOQBudgetingHeader

from ..base import FMT_INT, FMT_MONEY, BaseProjectReport, card, cards_section, column, fmt_int, info_section, table_section


class BudgetHeaderReport(BaseProjectReport):

    REPORT_NAME = 'Budget Headers'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget Headers'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        boq_header_code = params.get('boq_header_code')
        status = params.get('status')
        search = (params.get('search') or '').strip()

        queryset = BOQBudgetingHeader.objects.select_related(
            'boq_header_line__boq_header', 'boq_header_line__boq_header__project',
            'boq_header_line__boq_header__project_work', 'created_by',
        ).filter(
            boq_header_line__boq_header__project__project_type__company__id=company.id,
            boq_header_line__boq_header__project__project_location__in=self.ctx.user_locations,
        )

        if boq_header_code:
            queryset = queryset.filter(boq_header_line__boq_header__code=boq_header_code)
        if project is not None:
            queryset = queryset.filter(boq_header_line__boq_header__project__project_code=project.project_code)
        if status:
            queryset = queryset.filter(status=status.lower())
        if search:
            queryset = queryset.filter(
                Q(title__icontains=search) | Q(boq_header_line__boq_header__code__icontains=search)
                | Q(boq_header_line__boq_header__project__project_code__icontains=search)
            )

        queryset = queryset.order_by('-created_at')

        rows = [{
            'title': h.title,
            'boq_item': h.boq_header_line.item_name or h.boq_header_line.description[:60],
            'boq_header_code': h.boq_header_line.boq_header.code,
            'project_name': h.boq_header_line.boq_header.project.project_name,
            'work_name': h.boq_header_line.boq_header.project_work.project_work_name,
            'status': h.get_status_display(),
            'vat': h.vat,
            'created_by': h.created_by.employee_full_name if h.created_by else '—',
        } for h in queryset]

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'status': status or 'All statuses',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Budget Headers', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Approved', fmt_int(sum(1 for r in rows if r['status'] == 'Approved')),
                     color='success', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Budget Headers',
                columns=[
                    column('title', 'Title', width=1.4, excel_width=24),
                    column('boq_item', 'BOQ Item', width=1.3, excel_width=24),
                    column('boq_header_code', 'BOQ Header', width=1.0, excel_width=18),
                    column('project_name', 'Project', width=1.2, excel_width=22),
                    column('work_name', 'Work', width=1.2, excel_width=22),
                    column('status', 'Status', width=0.8, excel_width=14),
                    column('vat', 'VAT', FMT_MONEY, width=0.7),
                    column('created_by', 'Created By', width=1.1, excel_width=20),
                ],
                rows=rows,
                empty_text='No budget header found for the selected filters.',
            ),
        ]
        return {'company': company, 'sub_title': 'Budget overview', 'sections': sections}
