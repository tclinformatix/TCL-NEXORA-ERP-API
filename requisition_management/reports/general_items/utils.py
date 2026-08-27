"""
C3 — General (Non-Budgeted) Items.

Requisitioned items that never touch a BOQ budget line — overhead, mess and
incidental spend. Grouped by project, broken down by item category, with
``BudgetUtils.get_general_committed_quantity`` giving the per-(project, item)
committed figure the same way the budget check itself does.
"""

from django.db.models import Q, Sum, Value
from django.db.models.functions import Coalesce

from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from requisition_management.models import RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, group_row, info_section, subtotal_row,
    table_section,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('item', 'Item', width=1.6, excel_width=26),
    column('category', 'Category', width=1.2, excel_width=20),
    column('unit', 'Unit', width=0.5, align='center', excel_width=8),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=0.9),
    column('committed_qty', 'Committed Qty (Project)', FMT_NUMBER, width=1.3),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('price', 'Price', FMT_MONEY, width=1.1),
    column('requisition_no', 'Requisition No', width=1.2, excel_width=20),
]


class GeneralItemsReport(BaseRequisitionReport):

    REPORT_NAME = 'General (Non-Budgeted) Items'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'General Items'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        statuses = ctx.status_filter(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('general-items'))

        requisitions = ctx.base_queryset(company).filter(
            requisition_status__in=statuses,
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)

        search = (params.get('search') or '').strip()
        if search:
            requisitions = requisitions.filter(Q(requisition_no__icontains=search))

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions, requisition_item_type='GENERAL_ITEMS')
                .select_related('requisition', 'requisition__project', 'unit',
                                'requisition_item', 'requisition_item__sub_category__category')
                .order_by('requisition__project__project_code', 'requisition_item__name'))
        if item_category:
            lines = lines.filter(requisition_item__sub_category__category=item_category)

        line_list = list(lines)

        rows = []
        stack = []
        prev_project = None
        committed_cache = {}

        def close_project():
            if stack:
                grp = stack.pop()
                rows.append(subtotal_row(f'Grand Total — {grp["label"]}',
                                         {'price': grp['sums']['price']}, level=0, grand=True))

        total_value = ZERO
        for line in line_list:
            req = line.requisition
            proj_key = req.project_id
            if proj_key != prev_project:
                close_project()
                label = req.project.short_name or req.project.project_name
                rows.append(group_row(label, level=0))
                stack.append({'label': label, 'sums': {'price': ZERO}})
                prev_project = proj_key

            cache_key = (req.project_id, line.requisition_item_id)
            if cache_key not in committed_cache:
                committed_cache[cache_key] = BudgetUtils.get_general_committed_quantity(
                    req.project, line.requisition_item)
            sub_category = line.requisition_item.sub_category
            category = sub_category.category if sub_category else None

            row = {
                'item': line.requisition_item.name,
                'category': category.name if category else 'Uncategorised',
                'unit': getattr(line.unit, 'symbol', None) or '',
                'req_qty': line.requisition_quantity,
                'committed_qty': committed_cache[cache_key],
                'unit_price': line.unit_price,
                'price': line.line_total,
                'requisition_no': req.requisition_no,
            }
            rows.append(row)
            if stack:
                stack[-1]['sums']['price'] += line.line_total or ZERO
            total_value += line.line_total or ZERO

        close_project()

        by_category = {}
        for line in line_list:
            sub_category = line.requisition_item.sub_category
            category = sub_category.category.name if sub_category and sub_category.category else 'Uncategorised'
            entry = by_category.setdefault(category, {'category': category, 'lines': 0, 'value': ZERO})
            entry['lines'] += 1
            entry['value'] += line.line_total or ZERO

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
        }

        sections = [
            cards_section([
                card('General Item Lines', fmt_int(len(line_list)), color='primary', fmt=FMT_INT),
                card('Total Value', fmt_number(total_value), color='success', excel_sum='price'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Item Category',
                rows=sorted(by_category.values(), key=lambda r: -r['value']),
                columns=[column('category', 'Category', width=1.6, excel_width=24),
                        column('lines', 'Lines', FMT_INT, width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'category', 'value', title='Value by Category'),
                share_column='value',
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='General Items — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'price': 'sum'},
                empty_text='No general (non-budgeted) items match the selected filters.',
                grouped=True,
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
