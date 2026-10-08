"""
D1 — Purchase Spend Analysis.

Committed purchase spend (``COMMITTED_PO_STATES``) split by item category,
vendor, project and cost centre, each with share of total, plus a monthly
trend. Project/cost-centre are reached only through
``tagged_requisition_line__requisition`` — NULL for a direct PO — so that
slice explicitly buckets those lines under ``DIRECT_PO_LABEL`` rather than
dropping them from the breakdown (they still count in every other slice and
in the grand total).
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth

from ..base import (
    FMT_MONEY, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, chart_section, column,
    fmt_date, fmt_int, fmt_number, info_section,
)
from ..base.domain import (
    COMMITTED_PO_STATES, DIRECT_PO_LABEL, line_vendor_expression, vendor_line_filter,
)


class SpendAnalysisReport(BaseProcurementReport):

    REPORT_NAME = 'Purchase Spend Analysis'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Spend Analysis'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        item_category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)
        basis = ctx.po_date_basis(params)

        lines = ctx.base_po_line_queryset(company).filter(purchase_order__status__in=COMMITTED_PO_STATES)
        basis_field = f"purchase_order__{ctx.po_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            # Matches the shop on a line as well as the PO's supplier, so a local
            # shop's own lines inside an employee purchase are not invisible here.
            lines = lines.filter(vendor_line_filter(vendor))
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if cost_center:
            lines = lines.filter(tagged_requisition_line__requisition__cost_center=cost_center)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)

        value_expr = ExpressionWrapper(
            F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(line_value=value_expr)

        totals = lines.aggregate(
            total_value=Coalesce(Sum(value_expr), Value(ZERO)),
            po_count=Count('purchase_order', distinct=True),
        )
        grand_total = totals['total_value'] or ZERO

        def _share(rows, key='value'):
            for row in rows:
                row['share_pct'] = round(float(row[key]) / float(grand_total) * 100, 1) if grand_total else 0
            return rows

        by_category_raw = (
            lines.values('item__sub_category__category__name')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('-value')
        )
        by_category = _share([
            {'category': r['item__sub_category__category__name'] or 'Uncategorised', 'value': r['value']}
            for r in by_category_raw
        ])

        # Attribute each line to the shop it was actually bought from (its shop
        # bill), falling back to the PO's supplier.
        by_vendor_raw = (
            lines.annotate(vendor_label=line_vendor_expression())
            .values('vendor_label')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('-value')
        )
        by_vendor = _share([
            {'vendor': r['vendor_label'] or '— (vendor unassigned)', 'value': r['value']}
            for r in by_vendor_raw
        ])

        by_project_raw = (
            lines.values('tagged_requisition_line__requisition__project__project_name',
                        'tagged_requisition_line__requisition__project__short_name')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('-value')
        )
        by_project = _share([
            {'project': (r['tagged_requisition_line__requisition__project__short_name']
                        or r['tagged_requisition_line__requisition__project__project_name']
                        or DIRECT_PO_LABEL),
             'value': r['value']}
            for r in by_project_raw
        ])

        by_cost_center_raw = (
            lines.values('tagged_requisition_line__requisition__cost_center__cost_center_name')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('-value')
        )
        by_cost_center = _share([
            {'cost_center': r['tagged_requisition_line__requisition__cost_center__cost_center_name']
                        or DIRECT_PO_LABEL,
             'value': r['value']}
            for r in by_cost_center_raw
        ])

        trend_raw = list(
            lines.annotate(month=TruncMonth(basis_field))
            .values('month')
            .annotate(value=Coalesce(Sum(value_expr), Value(ZERO)))
            .order_by('month')
        )
        trend = [{'month': fmt_date(r['month'], '%b %Y'), 'value': r['value']} for r in trend_raw if r['month']]

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'item_category': item_category.name if item_category else 'All Categories',
        }

        sections = [
            cards_section([
                card('Committed POs', fmt_int(totals['po_count']), color='primary', fmt='int'),
                card('Total Spend', fmt_number(grand_total), color='success', excel_sum='total_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Item Category',
                rows=by_category,
                columns=[
                    column('category', 'Category', width=1.6, excel_width=26),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('donut', 'category', 'value', title='Spend by Category'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Vendor',
                rows=by_vendor,
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('bar', 'vendor', 'value', title='Spend by Vendor'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Project',
                rows=by_project,
                columns=[
                    column('project', 'Project', width=1.6, excel_width=26),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('bar', 'project', 'value', title='Spend by Project'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            breakdown_section(
                header='By Cost Center',
                rows=by_cost_center,
                columns=[
                    column('cost_center', 'Cost Center', width=1.6, excel_width=26),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('donut', 'cost_center', 'value', title='Spend by Cost Center'),
                share_column='value',
                totals={'value': 'sum'},
            ),
            chart_section(
                'line', 'Monthly Spend Trend', trend, 'month', 'value',
                columns=[
                    column('month', 'Month', width=1.2, excel_width=16),
                    column('value', 'Value', FMT_MONEY, width=1.2),
                ],
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
