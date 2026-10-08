"""
B1 — Vendor Purchase History.

Per vendor: PO count, line count, total base-currency value, distinct items
and average order value, ranked by spend. When a single vendor is selected
via ``?vendor=``, the detail table drills into that vendor's items instead of
listing every vendor — the same "detail changes shape when a dimension is
pinned" pattern as ``requisition_management/reports/item_history``.
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Min, Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    card, cards_section, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import COMMITTED_PO_STATES, line_vendor_expression, vendor_line_filter

MAX_ROWS = 2000

VENDOR_COLUMNS = [
    column('vendor', 'Vendor', width=1.8, excel_width=30),
    column('po_count', 'PO Count', FMT_NUMBER, width=0.9),
    column('line_count', 'Line Count', FMT_NUMBER, width=0.9),
    column('distinct_items', 'Distinct Items', FMT_NUMBER, width=1.0),
    column('total_value', 'Total Value', FMT_MONEY, width=1.2),
    column('avg_order_value', 'Avg Order Value', FMT_MONEY, width=1.2,
           formula='=IF({po_count}=0,0,{total_value}/{po_count})'),
    column('first_order', 'First Order', FMT_DATE, width=0.9),
    column('last_order', 'Last Order', FMT_DATE, width=0.9),
]

ITEM_DRILL_COLUMNS = [
    column('item_name', 'Item', width=1.8, excel_width=30),
    column('po_count', 'PO Count', FMT_NUMBER, width=0.9),
    column('qty', 'Ordered Qty', FMT_NUMBER, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.2),
    column('last_order', 'Last Order', FMT_DATE, width=0.9),
]


class VendorPurchaseHistoryReport(BaseProcurementReport):

    REPORT_NAME = 'Vendor Purchase History'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Vendor Purchase History'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)

        lines = ctx.base_po_line_queryset(company).filter(
            purchase_order__status__in=COMMITTED_PO_STATES,
            purchase_order__created_at__date__gte=date_from,
            purchase_order__created_at__date__lte=date_to,
        )
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)

        value_expr = ExpressionWrapper(
            F('ordered_quantity') * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(line_value=value_expr)

        if vendor:
            lines = lines.filter(vendor_line_filter(vendor))

            by_item_raw = (
                lines.values('item__name')
                .annotate(
                    po_count=Count('purchase_order', distinct=True),
                    qty=Coalesce(Sum('ordered_quantity'), Value(ZERO)),
                    value=Coalesce(Sum(value_expr), Value(ZERO)),
                    last_order=Max('purchase_order__created_at'),
                ).order_by('-value')
            )
            rows = [{
                'item_name': r['item__name'], 'po_count': r['po_count'], 'qty': r['qty'],
                'value': r['value'], 'last_order': r['last_order'],
            } for r in by_item_raw[:MAX_ROWS]]
            detail_columns = ITEM_DRILL_COLUMNS
            detail_header = f'{vendor.supplier_name} — Purchase History by Item'
            totals_spec = {'qty': 'sum', 'value': 'sum'}
        else:
            by_vendor_raw = (
                # Grouped on the resolved vendor label, not the PO's supplier id:
                # that id is NULL for every employee purchase, which would collapse
                # all local shops into one row.
                lines.annotate(vendor_label=line_vendor_expression())
                .values('vendor_label')
                .annotate(
                    po_count=Count('purchase_order', distinct=True),
                    line_count=Count('id'),
                    distinct_items=Count('item', distinct=True),
                    total_value=Coalesce(Sum(value_expr), Value(ZERO)),
                    first_order=Min('purchase_order__created_at'),
                    last_order=Max('purchase_order__created_at'),
                ).order_by('-total_value')
            )
            rows = []
            for r in by_vendor_raw[:MAX_ROWS]:
                rows.append({
                    'vendor': r['vendor_label'] or '— (vendor unassigned)',
                    'po_count': r['po_count'],
                    'line_count': r['line_count'],
                    'distinct_items': r['distinct_items'],
                    'total_value': r['total_value'],
                    'first_order': r['first_order'],
                    'last_order': r['last_order'],
                })
            detail_columns = VENDOR_COLUMNS
            detail_header = 'Vendor Purchase History — Detail'
            totals_spec = {'po_count': 'sum', 'line_count': 'sum', 'total_value': 'sum'}

        totals = lines.annotate(vendor_label=line_vendor_expression()).aggregate(
            po_count=Count('purchase_order', distinct=True),
            total_value=Coalesce(Sum(value_expr), Value(ZERO)),
            vendor_count=Count('vendor_label', distinct=True),
        )

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'vendor': vendor.supplier_name if vendor else 'All Vendors (ranked by spend)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
        }

        sections = [
            cards_section([
                card('Vendors' if not vendor else 'Purchase Orders',
                     fmt_int(totals['vendor_count'] if not vendor else totals['po_count']),
                     color='primary', fmt='int'),
                card('Purchase Orders' if not vendor else 'Items Purchased',
                     fmt_int(totals['po_count'] if not vendor else len(rows)), color='info', fmt='int'),
                card('Total Value', fmt_number(totals['total_value']), color='success',
                     excel_sum='total_value' if not vendor else 'value'),
            ]),
            info_section(info),
            table_section(
                header=detail_header,
                columns=detail_columns,
                rows=rows,
                totals=totals_spec,
                empty_text='No purchase history matches the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
