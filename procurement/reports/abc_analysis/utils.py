"""
D2 — Procurement ABC Analysis.

Items ranked by purchase spend (committed PO lines, base currency) with the
cumulative Pareto curve and A (<=80%) / B (<=95%) / C classes. Distinct from
``inventory_management.reports.abc_analysis``, which classifies on
*consumption* value from the stock ledger — this classifies on what was
actually bought.
"""

from django.db.models import DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import COMMITTED_PO_STATES

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('rank', 'Rank', FMT_NUMBER, width=0.6),
    column('item_name', 'Item', width=1.8, excel_width=30),
    column('category', 'Category', width=1.2, excel_width=20),
    column('qty', 'Ordered Qty', FMT_NUMBER, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.2),
    column('share_pct', 'Share %', FMT_PERCENT, width=0.9),
    column('cumulative_pct', 'Cumulative %', FMT_PERCENT, width=1.0),
    column('abc_class', 'Class', width=0.6, align='center', excel_width=8),
]


def _classify(cumulative_pct):
    if cumulative_pct <= 80:
        return 'A'
    if cumulative_pct <= 95:
        return 'B'
    return 'C'


class ABCAnalysisReport(BaseProcurementReport):

    REPORT_NAME = 'Procurement ABC Analysis'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'ABC Analysis'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)
        basis = ctx.po_date_basis(params)

        lines = ctx.base_po_line_queryset(company).filter(purchase_order__status__in=COMMITTED_PO_STATES)
        basis_field = f"purchase_order__{ctx.po_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            lines = lines.filter(purchase_order__supplier=vendor)
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)

        value_expr = ExpressionWrapper(
            F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        by_item_raw = (
            lines.values('item__id', 'item__name', 'item__sub_category__category__name')
            .annotate(qty=Coalesce(Sum('ordered_quantity'), Value(ZERO)),
                     value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('-value')
        )

        total_items = by_item_raw.count()
        items = list(by_item_raw[:MAX_ROWS])
        grand_total = sum((i['value'] for i in items), ZERO)
        # Grand total must reflect the FULL filtered set, not the MAX_ROWS-capped
        # slice — recompute via aggregate if truncated.
        if total_items > len(items):
            grand_total = lines.aggregate(total=Coalesce(Sum(value_expr), Value(ZERO)))['total']

        rows = []
        cumulative = ZERO
        class_totals = {'A': {'abc_class': 'A', 'items': 0, 'value': ZERO},
                        'B': {'abc_class': 'B', 'items': 0, 'value': ZERO},
                        'C': {'abc_class': 'C', 'items': 0, 'value': ZERO}}
        for idx, item in enumerate(items, start=1):
            cumulative += item['value']
            cumulative_pct = round(float(cumulative) / float(grand_total) * 100, 2) if grand_total else 0
            share_pct = round(float(item['value']) / float(grand_total) * 100, 2) if grand_total else 0
            abc_class = _classify(cumulative_pct)
            rows.append({
                'rank': idx,
                'item_name': item['item__name'],
                'category': item['item__sub_category__category__name'] or 'Uncategorised',
                'qty': item['qty'],
                'value': item['value'],
                'share_pct': share_pct,
                'cumulative_pct': cumulative_pct,
                'abc_class': abc_class,
            })
            class_totals[abc_class]['items'] += 1
            class_totals[abc_class]['value'] += item['value']

        truncated = total_items > len(items)

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
            'classification_basis': 'A <=80% cumulative spend, B <=95%, C remainder',
        }
        if truncated:
            info['note'] = (f'Ranking covers the top {MAX_ROWS:,} of {total_items:,} items by spend; '
                            'cumulative % is computed against the full filtered total.')

        sections = [
            cards_section([
                card('Items Ranked', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Total Spend', fmt_number(grand_total), color='success', excel_sum='value'),
                card('Class A Items', fmt_int(class_totals['A']['items']), color='info', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Class',
                rows=list(class_totals.values()),
                columns=[
                    column('abc_class', 'Class', width=0.8, align='center', excel_width=8),
                    column('items', 'Items', FMT_NUMBER, width=1.0),
                    column('value', 'Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'abc_class', 'value', title='Spend by Class'),
                share_column='value',
                totals={'items': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Procurement ABC Analysis — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'qty': 'sum', 'value': 'sum'},
                empty_text='No purchase order lines match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
