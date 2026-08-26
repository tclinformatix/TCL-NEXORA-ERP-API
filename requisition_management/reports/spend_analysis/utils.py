"""
E1 — Requisition Spend Analysis.

Requisitioned value sliced by project, cost centre, item category and item
type, each with its share of total spend. A pure breakdown report — no
flat detail table, since the point is the shape of the spend, not the lines.
"""

from django.db.models import Sum, Value
from django.db.models.functions import Coalesce

from requisition_management.models import RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section,
)
from ..catalogue.registry import window_days

ITEM_TYPE_LABELS = {'BUDGETED_BOQ_ITEMS': 'Budgeted BOQ', 'GENERAL_ITEMS': 'General'}


class SpendAnalysisReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Spend Analysis'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Spend Analysis'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        statuses = ctx.status_filter(params)
        basis = ctx.date_basis(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('spend-analysis'))

        requisitions = ctx.base_queryset(company).filter(requisition_status__in=statuses)
        if project:
            requisitions = requisitions.filter(project=project)
        if cost_center:
            requisitions = requisitions.filter(cost_center=cost_center)

        basis_field = {
            'created': 'created_at__date', 'submitted': 'submitted_at__date',
            'approved': 'requisition_approval_date__date', 'required_by': 'required_by_date',
        }[basis]
        requisitions = requisitions.filter(**{f'{basis_field}__gte': date_from,
                                              f'{basis_field}__lte': date_to})

        lines = RequisitionLineItem.objects.filter(requisition__in=requisitions)

        total_value = lines.aggregate(value=Coalesce(Sum('line_total'), Value(ZERO)))['value']

        by_project = list(lines.values('requisition__project__project_name')
                          .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)))
                          .order_by('-value'))
        by_cost_center = list(lines.values('requisition__cost_center__cost_center_name')
                              .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)))
                              .order_by('-value'))
        by_category = list(lines.values('requisition_item__sub_category__category__name')
                           .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)))
                           .order_by('-value'))
        by_type = list(lines.values('requisition_item_type')
                       .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)))
                       .order_by('-value'))

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
        }

        sections = [
            cards_section([
                card('Total Spend', fmt_number(total_value), color='primary'),
                card('Projects', fmt_int(len(by_project)), color='info', fmt=FMT_INT),
                card('Item Categories', fmt_int(len(by_category)), color='success', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='By Project',
                rows=[{'project': r['requisition__project__project_name'] or '—', 'value': r['value']}
                     for r in by_project],
                columns=[column('project', 'Project', width=1.8, excel_width=28),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'project', 'value', title='Spend by Project'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Cost Center',
                rows=[{'cost_center': r['requisition__cost_center__cost_center_name'] or '—', 'value': r['value']}
                     for r in by_cost_center],
                columns=[column('cost_center', 'Cost Center', width=1.8, excel_width=28),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'cost_center', 'value', title='Spend by Cost Center'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Item Category',
                rows=[{'category': r['requisition_item__sub_category__category__name'] or 'Uncategorised',
                      'value': r['value']} for r in by_category],
                columns=[column('category', 'Category', width=1.8, excel_width=28),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'category', 'value', title='Spend by Category'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Item Type',
                rows=[{'type': ITEM_TYPE_LABELS.get(r['requisition_item_type'], r['requisition_item_type']),
                      'value': r['value']} for r in by_type],
                columns=[column('type', 'Item Type', width=1.4, excel_width=20),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'type', 'value', title='Spend by Item Type'),
                share_column='value',
                totals={'value': 'sum'},
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
