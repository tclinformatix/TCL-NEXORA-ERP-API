"""
BOQ Management — BOQ Line Items (company-wide list).

Every BOQ line item for a company across every BOQ header — mirrors
``BOQHeaderLineItemsUtils.fetch_company_boq_header_line_items``'s filters and
company/location scoping exactly. This is the plain BOQ Items *list* export;
the existing ``project_management/reports/boq_item/`` package (BOQ Item
Statement) is a separate, unrelated bespoke report and is untouched.
"""

from django.db.models import Q

from project_management.boq_management.models import BOQHeaderLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseProjectReport, card, cards_section, column, fmt_int,
    info_section, table_section,
)


class BOQLineItemReport(BaseProjectReport):

    REPORT_NAME = 'BOQ Line Items'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'BOQ Items'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        work_breakdown_id = params.get('work_breakdown_id') or params.get('work_breakdown')
        boq_header_code = params.get('boq_header_code')
        search = (params.get('search') or '').strip()

        queryset = BOQHeaderLineItem.objects.select_related(
            'boq_header', 'boq_header__project', 'work_breakdown', 'unit',
        ).filter(
            boq_header__project__project_type__company__id=company.id,
            boq_header__project__project_location__in=self.ctx.user_locations,
        )

        if project is not None:
            queryset = queryset.filter(boq_header__project__project_code=project.project_code)
        if work_breakdown_id:
            queryset = queryset.filter(work_breakdown__id=work_breakdown_id)
        if boq_header_code:
            queryset = queryset.filter(boq_header__code=boq_header_code)
        if search:
            queryset = queryset.filter(
                Q(code__icontains=search) | Q(item_name__icontains=search)
                | Q(unit__name__icontains=search) | Q(unit__symbol__icontains=search)
            )

        queryset = queryset.order_by('-pk')

        rows = [{
            'code': li.code or '—',
            'item_name': li.item_name or (li.description or '')[:60],
            'description': li.description,
            'boq_header_code': li.boq_header.code,
            'work_breakdown': li.work_breakdown.name if li.work_breakdown else '—',
            'unit': li.unit.symbol,
            'quantity': li.quantity,
            'rate': li.rate,
            'estimated_cost': li.estimated_cost,
            'reference_to_client_boq': li.reference_to_client_BOQ or '—',
        } for li in queryset]

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'boq_header': boq_header_code or 'All BOQ headers',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Line Items', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Total Estimated Cost', sum((r['estimated_cost'] or 0) for r in rows),
                     color='success', fmt=FMT_MONEY, excel_sum='estimated_cost'),
            ]),
            info_section(info),
            table_section(
                header='BOQ Line Items',
                columns=[
                    column('code', 'Code', width=1.1, excel_width=20),
                    column('item_name', 'Item', width=1.4, excel_width=24),
                    column('boq_header_code', 'BOQ Header', width=1.0, excel_width=18),
                    column('work_breakdown', 'Work Breakdown', width=1.2, excel_width=20),
                    column('unit', 'Unit', width=0.6, align='center'),
                    column('quantity', 'Quantity', FMT_NUMBER, width=0.9),
                    column('rate', 'Rate', FMT_MONEY, width=0.9),
                    column('estimated_cost', 'Estimated Cost', FMT_MONEY, width=1.0,
                           formula='={quantity}*{rate}'),
                    column('reference_to_client_boq', 'Client BOQ Ref.', width=1.1, excel_width=20),
                ],
                rows=rows,
                totals={'estimated_cost': 'sum'},
                empty_text='No BOQ line item found for the selected filters.',
            ),
        ]
        return {'company': company, 'sub_title': 'BOQ line items overview', 'sections': sections}
