"""
E2 — Top Requisitioned Items (Pareto).

Items ranked by requisitioned value with the cumulative Pareto curve and A /
B / C classes — same treatment as inventory's ABC Analysis
(``inventory_management.reports.abc_analysis``), applied to requisition
demand instead of stock consumption.
"""

from django.db.models import Count, F, Sum, Value
from django.db.models.functions import Coalesce

from requisition_management.models import RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)
from ..catalogue.registry import window_days

CLASS_A, CLASS_B, CLASS_C = 'A — top 80% of value', 'B — next 15%', 'C — last 5%'
PARETO_ITEMS = 15

SHARE_FORMULA = ('=IF(SUM({@value})=0,0,{value}/SUM({@value})*100)')
CUMULATIVE_FORMULA = ('=IF(SUM({@value})=0,0,'
                      'SUM(INDEX({@value},1):{value})/SUM({@value})*100)')

DETAIL_COLUMNS = [
    column('rank', 'Rank', FMT_INT, width=0.6),
    column('item_name', 'Item', width=2.0, excel_width=32),
    column('sku', 'SKU', width=0.9, excel_width=16),
    column('category', 'Category', width=1.4, excel_width=22),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.2),
    column('requisitions', 'Requisitions', FMT_INT, width=1.0),
    column('projects', 'Projects', FMT_INT, width=0.9),
    column('share_pct', '% of Total', FMT_PERCENT, width=0.9, formula=SHARE_FORMULA),
    column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0, formula=CUMULATIVE_FORMULA),
    column('abc_class', 'Class', width=1.4, align='center', excel_width=22),
]


class TopItemsReport(BaseRequisitionReport):

    REPORT_NAME = 'Top Requisitioned Items (Pareto)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Top Items'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        statuses = ctx.status_filter(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('top-items'))

        requisitions = ctx.base_queryset(company).filter(
            requisition_status__in=statuses,
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)

        lines = RequisitionLineItem.objects.filter(requisition__in=requisitions)
        if item_category:
            lines = lines.filter(requisition_item__sub_category__category=item_category)

        aggregated = list(lines.values('requisition_item_id')
                          .annotate(item_name=F('requisition_item__name'),
                                    sku=F('requisition_item__sku'),
                                    category=F('requisition_item__sub_category__category__name'),
                                    req_qty=Coalesce(Sum('requisition_quantity'), Value(ZERO)),
                                    value=Coalesce(Sum('line_total'), Value(ZERO)),
                                    requisitions=Count('requisition', distinct=True),
                                    projects=Count('requisition__project', distinct=True))
                          .order_by('-value'))

        total_value = sum((to_decimal(r['value']) for r in aggregated), ZERO)
        rows = []
        cumulative = ZERO
        for rank, r in enumerate(aggregated, start=1):
            value = to_decimal(r['value'])
            cumulative += value
            cumulative_pct = float(cumulative / total_value * 100) if total_value else 0.0
            rows.append({
                'rank': rank,
                'item_name': r['item_name'],
                'sku': r['sku'],
                'category': r['category'] or 'Uncategorised',
                'req_qty': to_decimal(r['req_qty']),
                'value': value,
                'requisitions': r['requisitions'],
                'projects': r['projects'],
                'share_pct': float(value / total_value * 100) if total_value else 0.0,
                'cumulative_pct': cumulative_pct,
                'abc_class': (CLASS_A if cumulative_pct <= 80
                             else CLASS_B if cumulative_pct <= 95 else CLASS_C),
            })

        by_class = {}
        for row in rows:
            entry = by_class.setdefault(row['abc_class'], {'abc_class': row['abc_class'], 'items': 0, 'value': ZERO})
            entry['items'] += 1
            entry['value'] += row['value']
        by_class_rows = [by_class[label] for label in (CLASS_A, CLASS_B, CLASS_C) if label in by_class]

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
        }

        sections = [
            cards_section([
                card('Items Requisitioned', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Class A Items', fmt_int(by_class.get(CLASS_A, {}).get('items', 0)),
                    color='danger', fmt=FMT_INT),
                card('Total Value', fmt_number(total_value), color='success', excel_sum='value'),
            ]),
            info_section(info),
            breakdown_section(
                header='Value Concentration by Class',
                rows=by_class_rows,
                columns=[column('abc_class', 'Class', width=1.8, excel_width=28),
                        column('items', 'Items', FMT_INT, width=0.8,
                               excel_agg=countif('abc_class', 'abc_class')),
                        column('value', 'Value', FMT_MONEY, width=1.3,
                               excel_agg=sumif('abc_class', 'abc_class', 'value'))],
                chart=chart('donut', 'abc_class', 'value', title='Value by Class'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header=f'Pareto Curve — Top {PARETO_ITEMS} Items',
                rows=rows[:PARETO_ITEMS],
                columns=[column('item_name', 'Item', width=2.0, excel_width=32),
                        column('value', 'Value', FMT_MONEY, width=1.3),
                        column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0),
                        column('abc_class', 'Class', width=1.4, align='center', excel_width=22)],
                chart=chart('pareto', 'item_name', 'value', title='Requisition Value Pareto'),
                totals={'value': 'sum'},
            ),
            table_section(
                header='Top Items — Detail (highest value first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'req_qty': 'sum', 'value': 'sum'},
                serial=False,
                empty_text='No requisition lines match the selected filters.',
            ),
            note_section(
                'Items are ranked by requisitioned value and classified on cumulative share: A up to '
                '80%, B up to 95%, C the remainder — the same rule inventory\'s ABC Analysis applies.',
                header='How the classes are assigned',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
