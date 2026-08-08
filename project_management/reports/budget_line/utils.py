"""
Budget Management — Budget Items (company-wide list).

Every BOQ budgeting line for a company — mirrors
``BOQBudgetingLineUtils.fetch_company_boq_budgeting_line``'s filters and
company/location scoping exactly, including that it shows lines across every
version unless narrowed to one ``boq_budgeting_header_id`` + ``version_id``,
the same as the list page.

Committed / open-commitment / available reuse the single definition the list
and detail serializers already share (``_committed_quantity``), rather than
recomputing the requisition-quantity aggregation a second, possibly divergent,
way.
"""

from decimal import Decimal

from django.db.models import Q

from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from project_management.budgeting_and_estimation.serializers.boq_budgeting_line_serializer import (
    _committed_quantity,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseProjectReport, card, cards_section, column, fmt_int,
    info_section, table_section,
)

_ITEM_TYPE_LABELS = {'raw_material': 'Raw Material', 'service': 'Service', 'overhead': 'Overhead'}


class BudgetLineReport(BaseProjectReport):

    REPORT_NAME = 'Budget Items'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget Items'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        project = self.ctx.resolve_project(params, company)
        boq_header_pk = params.get('boq_header_pk')
        boq_header_line_item_pk = params.get('boq_header_line_item_pk')
        boq_budgeting_header_id = params.get('boq_budgeting_header_id')
        version_id = params.get('version_id')
        search = (params.get('search') or '').strip()

        queryset = BOQBudgetingLine.objects.select_related(
            'boq_budgeting_header', 'version_id', 'boq_item', 'boq_item__sub_category__category', 'unit',
        ).filter(
            boq_budgeting_header__boq_header_line__boq_header__project__project_type__company__id=company.id,
            boq_budgeting_header__boq_header_line__boq_header__project__project_location__in=self.ctx.user_locations,
        )

        if project is not None:
            queryset = queryset.filter(
                boq_budgeting_header__boq_header_line__boq_header__project__project_code=project.project_code,
            )
        if boq_header_pk:
            queryset = queryset.filter(
                boq_budgeting_header__boq_header_line__boq_header__pk=boq_header_pk,
            )
        if boq_header_line_item_pk:
            queryset = queryset.filter(
                boq_budgeting_header__boq_header_line__pk=boq_header_line_item_pk,
            )
        if boq_budgeting_header_id:
            queryset = queryset.filter(boq_budgeting_header__id=boq_budgeting_header_id)
        if version_id and boq_budgeting_header_id:
            queryset = queryset.filter(version_id=version_id, boq_budgeting_header__id=boq_budgeting_header_id)
        if search:
            queryset = queryset.filter(
                Q(boq_item_type__icontains=search) | Q(boq_item__name__icontains=search)
                | Q(boq_item__sub_category__name__icontains=search)
                | Q(boq_item__sub_category__category__name__icontains=search)
            )

        queryset = queryset.order_by('-created_at')

        rows = []
        for line in queryset:
            committed = _committed_quantity(line)
            rows.append({
                'item_name': line.boq_item.name,
                'item_type': _ITEM_TYPE_LABELS.get(line.boq_item_type, line.boq_item_type or '—'),
                'budget_title': line.boq_budgeting_header.title,
                'version_no': line.version_id.version_no if line.version_id else '—',
                'unit': line.unit.symbol,
                'planned_quantity': line.planned_quantity,
                'planned_rate': line.planned_rate,
                'planned_cost': line.planned_cost,
                'consumption': line.consumption or Decimal('0'),
                'committed_quantity': committed,
                'available': Decimal(line.planned_quantity or 0) - committed,
            })

        info = {
            'company': company.company_name,
            'project': project.project_name if project else 'All projects',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Budget Items', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Total Planned Cost', sum((r['planned_cost'] or 0) for r in rows),
                     color='success', fmt=FMT_MONEY, excel_sum='planned_cost'),
            ]),
            info_section(info),
            table_section(
                header='Budget Items',
                columns=[
                    column('item_name', 'Item', width=1.3, excel_width=24),
                    column('item_type', 'Type', width=0.9, excel_width=16),
                    column('budget_title', 'Budget', width=1.2, excel_width=22),
                    column('version_no', 'Version', width=0.6, align='center'),
                    column('unit', 'Unit', width=0.6, align='center'),
                    column('planned_quantity', 'Planned Qty', FMT_NUMBER, width=0.9),
                    column('planned_rate', 'Planned Rate', FMT_MONEY, width=0.9),
                    column('planned_cost', 'Planned Cost', FMT_MONEY, width=1.0,
                           formula='={planned_quantity}*{planned_rate}'),
                    column('consumption', 'Consumption', FMT_NUMBER, width=0.9),
                    column('committed_quantity', 'Committed', FMT_NUMBER, width=0.9),
                    column('available', 'Available', FMT_NUMBER, width=0.9),
                ],
                rows=rows,
                totals={'planned_cost': 'sum'},
                empty_text='No budget item found for the selected filters.',
            ),
        ]
        return {'company': company, 'sub_title': 'Budget items overview', 'sections': sections}
